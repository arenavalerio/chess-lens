"""Social-clip evidence and selection helpers for explained chess moments."""

from __future__ import annotations

from typing import Any

import chess
import chess.engine

from .key_moves import (
    _analyse_key_move_positions,
    _attach_key_move_hce,
    _build_key_move_candidate,
    _key_move_mover_win_probability,
    _key_move_phase,
    _key_move_white_win_probability,
    _score_search_info,
)
from .key_moves import _terminal_key_move_played_eval as terminal_eval

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 100,
}
PV_LIMIT = 6
CONSEQUENCE_LIMIT = 6
HCE_MIN_SHIFT = 0.12
HCE_DOMINANCE = 0.5
CLIP_THRESHOLD = 0.60
NON_OBVIOUS_THRESHOLD = 0.40
THEME_CLARITY_THRESHOLD = 0.40
CONSEQUENCE_THRESHOLD = 0.40
MCP_VERIFY_LIMIT = 8

SPECIAL_THEMES = ("mating_attack", "sacrifice", "fork", "double_attack", "promotion")
STRATEGIC_THEMES = (
    "prophylaxis",
    "king_safety",
    "passed_pawn",
    "pawn_structure",
    "defence",
    "piece_activity",
    "outpost",
    "threat",
    "initiative",
    "positional_improvement",
)
THEME_PRIORITY = (
    *SPECIAL_THEMES,
    "prophylaxis",
    "king_safety",
    "passed_pawn",
    "pawn_structure",
    "defence",
    "piece_activity",
    "outpost",
    "threat",
    "initiative",
    "only_move_defence",
    "forced_concession",
    "positional_improvement",
    "forcing_check",
    "evaluation_swing",
)


def _piece_value(piece_type: int | None) -> int:
    return PIECE_VALUES.get(piece_type, 0) if piece_type is not None else 0


def _material_total(board: chess.Board, color: chess.Color) -> int:
    return sum(
        _piece_value(piece_type) * len(board.pieces(piece_type, color))
        for piece_type in (
            chess.PAWN,
            chess.KNIGHT,
            chess.BISHOP,
            chess.ROOK,
            chess.QUEEN,
        )
    )


def _format_pv_san(fen: str, pv: list[str]) -> list[str]:
    """Render UCI PV plies as SAN, falling back to UCI for illegal tails."""
    board = chess.Board(fen)
    formatted: list[str] = []
    for raw in pv[:PV_LIMIT]:
        try:
            move = chess.Move.from_uci(raw)
        except ValueError:
            formatted.append(raw)
            break
        if not board.is_legal(move):
            formatted.append(raw)
            continue
        formatted.append(board.san(move))
        board.push(move)
    return formatted


def _build_contexts(
    parsed: dict[str, Any], records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Derive per-ply board and move context without rerunning the engine."""
    plies = parsed["plies"]
    contexts: list[dict[str, Any]] = []
    previous_capture_square: int | None = None
    for index, ply in enumerate(plies):
        before = chess.Board(ply["before_fen"])
        after = chess.Board(ply["after_fen"])
        move = chess.Move.from_uci(ply["uci"])
        mover = ply["mover"]
        mover_color = chess.WHITE if mover == "white" else chess.BLACK
        opponent_color = not mover_color
        material_delta = (
            _material_total(after, mover_color) - _material_total(after, opponent_color)
        ) - (
            _material_total(before, mover_color)
            - _material_total(before, opponent_color)
        )
        capture = before.is_capture(move)
        immediate_recapture = bool(
            capture
            and previous_capture_square is not None
            and move.to_square == previous_capture_square
        )
        moved_piece = before.piece_type_at(move.from_square)
        record = records[index]
        best_pv = list(record.get("best_pv", []))[:PV_LIMIT]
        played_pv = list(record.get("played_pv", []))[:PV_LIMIT]
        context: dict[str, Any] = {
            "legal_moves": record.get("legal_moves", before.legal_moves.count()),
            "capture": capture,
            "immediate_recapture": immediate_recapture,
            "gives_check": after.is_check(),
            "gives_mate": after.is_checkmate(),
            "material_delta": material_delta,
            "sole_legal_reply": record.get("legal_moves") == 1,
            "game_ending": after.is_game_over(claim_draw=True),
            "last_ply": index == len(plies) - 1,
            "moved_piece_type": moved_piece,
            "moved_piece_value": _piece_value(moved_piece),
            "promotion": move.promotion is not None,
            "en_passant": before.is_en_passant(move),
            "castling": before.is_castling(move),
            "best_pv": _format_pv_san(ply["before_fen"], best_pv),
            "played_pv": _format_pv_san(ply["after_fen"], played_pv),
        }
        if capture:
            context["capture_square"] = chess.square_name(move.to_square)
        contexts.append(context)
        previous_capture_square = move.to_square if capture else None
    return contexts


def _move_motifs(
    before: chess.Board,
    after: chess.Board,
    move: chess.Move,
    mover_color: chess.Color,
) -> dict[str, Any]:
    """Classify conservative move motifs from the before/after boards."""
    moved_piece = before.piece_type_at(move.from_square)
    moved_value = _piece_value(moved_piece)
    attackers = after.attackers(not mover_color, move.to_square)
    attacker_values = [
        _piece_value(after.piece_type_at(sq)) for sq in attackers if after.piece_at(sq)
    ]
    sacrifice = bool(
        moved_piece != chess.KING
        and moved_value > 0
        and attacker_values
        and min(attacker_values) < moved_value
    )
    targets: list[int] = []
    for square in after.attacks(move.to_square):
        piece = after.piece_at(square)
        if piece is not None and piece.color != mover_color:
            targets.append(_piece_value(piece.piece_type))
    multi_target = len(targets) >= 2 and sum(value >= 3 for value in targets) >= 1
    if multi_target and moved_piece in (chess.KNIGHT, chess.PAWN):
        fork = True
        double_attack = False
    else:
        fork = False
        double_attack = multi_target
    return {
        "sacrifice": sacrifice,
        "fork": fork,
        "double_attack": double_attack,
        "attack_count": len(targets),
    }


def _geometry_purposes(
    before: chess.Board,
    after: chess.Board,
    move: chess.Move,
    mover_color: chess.Color,
    motifs: dict[str, Any],
) -> list[str]:
    """Detect explainable strategic purposes from board geometry."""
    purposes: set[str] = set()
    moved_piece = before.piece_type_at(move.from_square)
    enemy = not mover_color
    if before.is_castling(move):
        purposes.add("king_safety")
    king_square = before.king(mover_color)
    if king_square is not None:
        distance = max(
            abs(chess.square_file(move.from_square) - chess.square_file(king_square)),
            abs(chess.square_rank(move.from_square) - chess.square_rank(king_square)),
        )
        if moved_piece == chess.PAWN and distance <= 1 and not before.is_capture(move):
            purposes.add("prophylaxis")
    before_activity = len(before.attacks(move.from_square))
    after_activity = len(after.attacks(move.to_square))
    if after_activity - before_activity >= 2:
        purposes.add("piece_activity")
    for square, piece in before.piece_map().items():
        if piece.color != mover_color or not before.is_attacked_by(enemy, square):
            continue
        if move.to_square in after.attackers(mover_color, square):
            purposes.add("defence")
            break
    if motifs["attack_count"] >= 1 and moved_piece != chess.KING:
        purposes.add("threat")
    if moved_piece == chess.PAWN and not before.is_capture(move):
        rank = chess.square_rank(move.to_square)
        relative_rank = rank if mover_color == chess.WHITE else 7 - rank
        if relative_rank >= 3 or chess.square_file(move.to_square) in range(2, 6):
            purposes.add("pawn_structure")
    order = (
        "prophylaxis",
        "king_safety",
        "defence",
        "piece_activity",
        "threat",
        "pawn_structure",
    )
    return [name for name in order if name in purposes]


def _hce_family(feature_name: str) -> str:
    name = feature_name.lower()
    if "king" in name or "safety" in name:
        return "king_safety"
    if "passed" in name:
        return "passed_pawn"
    if "pawn" in name or "weak" in name:
        return "pawn_structure"
    if "outpost" in name:
        return "outpost"
    if "initiative" in name:
        return "initiative"
    if "threat" in name:
        return "threat"
    if any(
        word in name
        for word in ("mobility", "knight", "bishop", "rook", "queen", "activity")
    ):
        return "piece_activity"
    return "positional_improvement"


def _dominant_hce_feature(
    hce_deltas: dict[str, Any] | None, mover: str
) -> tuple[str, float] | None:
    if not hce_deltas:
        return None
    shifts: dict[str, float] = {}
    for key, value in hce_deltas.items():
        if key in ("total", "Material"):
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        signed = float(value) if mover == "white" else -float(value)
        if signed > 0.0:
            shifts[key] = signed
    if not shifts:
        return None
    total_abs = sum(abs(value) for value in shifts.values())
    name, strongest = max(shifts.items(), key=lambda item: abs(item[1]))
    if abs(strongest) < HCE_MIN_SHIFT or total_abs == 0.0:
        return None
    if abs(strongest) / total_abs < HCE_DOMINANCE:
        return None
    return name, strongest


def _best_hce_feature(
    missed_deltas: dict[str, Any] | None, mover: str
) -> tuple[str, float] | None:
    """Interpret played-minus-best deltas as features the best move preserves."""
    if not missed_deltas:
        return None
    inverted: dict[str, Any] = {}
    for key, value in missed_deltas.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            inverted[key] = -float(value)
        else:
            inverted[key] = value
    return _dominant_hce_feature(inverted, mover)


def _dominant_family(
    dominant: tuple[str, float] | None, *, capture: bool
) -> str | None:
    if dominant is None:
        return None
    name, _ = dominant
    if capture and name.lower() in {"pawns", "material"}:
        return None
    return _hce_family(name)


def _move_outcome_motifs(
    before: chess.Board, move: chess.Move, mover_color: chess.Color
) -> tuple[dict[str, Any], list[str]]:
    after = before.copy()
    if not before.is_legal(move):
        return (
            {
                "sacrifice": False,
                "fork": False,
                "double_attack": False,
                "attack_count": 0,
            },
            [],
        )
    after.push(move)
    motifs = _move_motifs(before, after, move, mover_color)
    purposes = _geometry_purposes(before, after, move, mover_color, motifs)
    return motifs, purposes


def _best_move_theme(
    board_before: chess.Board,
    best_uci: str,
    mover: str,
    missed_dominant: tuple[str, float] | None,
) -> str | None:
    mover_color = chess.WHITE if mover == "white" else chess.BLACK
    try:
        move = chess.Move.from_uci(best_uci)
    except ValueError:
        move = None
    if move is not None and board_before.is_legal(move):
        after = board_before.copy()
        after.push(move)
        motifs = _move_motifs(board_before, after, move, mover_color)
        purposes = _geometry_purposes(board_before, after, move, mover_color, motifs)
        if after.is_checkmate():
            return "mating_attack"
        if motifs["sacrifice"]:
            return "sacrifice"
        if motifs["fork"]:
            return "fork"
        if motifs["double_attack"]:
            return "double_attack"
        if move.promotion is not None:
            return "promotion"
        if purposes:
            return purposes[0]
    missed_family = _dominant_family(missed_dominant, capture=False)
    if missed_family is not None:
        return missed_family
    return None


def _mover_advantage(evaluation: dict[str, Any], mover: str) -> float:
    white = _key_move_white_win_probability(evaluation)
    return white if mover == "white" else 1.0 - white


def _consequence_assessment(
    parsed: dict[str, Any],
    records: list[dict[str, Any]],
    contexts: list[dict[str, Any]],
    index: int,
    *,
    is_error: bool,
) -> dict[str, Any]:
    plies = parsed["plies"]
    mover = plies[index]["mover"]
    root_ply = plies[index]["ply"]
    root_after_adv = _mover_advantage(records[index]["played_eval"], mover)
    played_pv = list(records[index].get("played_pv", []))[:PV_LIMIT]
    available: list[int] = []
    concrete: list[int] = []
    mate_ply: int | None = None
    reversal_ply: int | None = None
    reversal_offset: int | None = None
    material_recovered_ply: int | None = None
    cumulative = int(contexts[index].get("material_delta", 0))
    minimum_cumulative = cumulative
    matched = 0
    still_matching = bool(played_pv)
    for offset in range(1, CONSEQUENCE_LIMIT + 1):
        following = index + offset
        if following >= len(plies):
            break
        ply = plies[following]
        available.append(ply["ply"])
        following_ctx = contexts[following]
        advantage = _mover_advantage(records[following]["played_eval"], mover)
        if reversal_ply is None:
            reversed_now = (
                advantage - root_after_adv >= 0.20
                if is_error
                else root_after_adv - advantage >= 0.20
            )
            if reversed_now:
                reversal_ply = ply["ply"]
                reversal_offset = offset
        if (
            following_ctx["capture"]
            or following_ctx["gives_check"]
            or following_ctx["gives_mate"]
        ):
            concrete.append(ply["ply"])
        if following_ctx["gives_mate"] and mate_ply is None:
            mate_ply = ply["ply"]
        delta = int(following_ctx["material_delta"])
        if ply["mover"] != mover:
            delta = -delta
        cumulative += delta
        minimum_cumulative = min(minimum_cumulative, cumulative)
        if (
            material_recovered_ply is None
            and minimum_cumulative < 0
            and cumulative >= 0
        ):
            material_recovered_ply = ply["ply"]
        if still_matching and matched < len(played_pv):
            still_matching = ply["uci"] == played_pv[matched]
            if still_matching:
                matched += 1
        else:
            still_matching = False
    immediate_reversal = (
        reversal_offset is not None and reversal_offset <= CONSEQUENCE_LIMIT
    )
    persistent = reversal_ply is None
    return {
        "available_plies": available,
        "pv_matched_plies": matched,
        "concrete_plies": concrete,
        "mate_ply": mate_ply,
        "material_recovered_ply": material_recovered_ply,
        "reversal_ply": reversal_ply,
        "persistent": persistent,
        "immediate_reversal": immediate_reversal,
        "assessment": (
            "reversed"
            if reversal_ply is not None
            else "durable"
            if matched >= 2 or concrete or material_recovered_ply is not None
            else "persistent"
        ),
        "root_ply": root_ply,
    }


def _has_visible_consequence(consequence: dict[str, Any]) -> bool:
    return bool(
        consequence["persistent"]
        and (
            consequence["pv_matched_plies"] >= 2
            or consequence["concrete_plies"]
            or consequence["material_recovered_ply"] is not None
        )
    )


def _direct_special_tags(context: dict[str, Any], motifs: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    if context["gives_mate"]:
        tags.append("mating_attack")
    if motifs["sacrifice"]:
        tags.append("sacrifice")
    if motifs["fork"]:
        tags.append("fork")
    elif motifs["double_attack"]:
        tags.append("double_attack")
    if context["promotion"]:
        tags.append("promotion")
    return tags


def _strategic_tags(geometry: list[str], dominant_family: str | None) -> list[str]:
    tags = list(geometry)
    if dominant_family is not None and dominant_family not in tags:
        tags.append(dominant_family)
    return tags


def _theme_clarity(family: str, unique: list[str]) -> float:
    count = len(unique) - 1
    if family in SPECIAL_THEMES:
        clarity = max(0.65, 0.95 - 0.08 * count)
    elif family in STRATEGIC_THEMES:
        clarity = max(0.70, 0.90 - 0.07 * count)
    elif family in {"only_move_defence", "forced_concession"}:
        clarity = max(0.65, 0.78 - 0.06 * count)
    elif family == "positional_improvement":
        clarity = 0.78
    elif family == "evaluation_swing":
        clarity = 0.25
    else:
        clarity = 0.30
    return round(clarity, 4)


def _theme_tags(
    *,
    is_error: bool,
    is_strategic: bool,
    is_sharp_best: bool,
    context: dict[str, Any],
    motifs: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    best_theme: str | None,
    consequence: dict[str, Any],
) -> list[str]:
    tags: list[str] = []
    if is_error and best_theme in SPECIAL_THEMES:
        tags.append(best_theme)
    tags.extend(_direct_special_tags(context, motifs))
    if is_strategic:
        tags.extend(_strategic_tags(geometry, dominant_family))
    if is_error and _has_visible_consequence(consequence):
        tags.append("forced_concession")
    if not tags and is_sharp_best and not context["capture"]:
        tags.append("only_move_defence")
    if is_error and best_theme is not None:
        tags.append(best_theme)
    if not tags and context["gives_check"]:
        tags.append("forcing_check")
    if not tags:
        tags.append("evaluation_swing")
    return list(dict.fromkeys(tags))


def _classify_themes(
    *,
    is_error: bool,
    is_strategic: bool,
    is_sharp_best: bool,
    context: dict[str, Any],
    motifs: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    best_theme: str | None,
    consequence: dict[str, Any],
) -> tuple[str, list[str], float]:
    unique = _theme_tags(
        is_error=is_error,
        is_strategic=is_strategic,
        is_sharp_best=is_sharp_best,
        context=context,
        motifs=motifs,
        geometry=geometry,
        dominant_family=dominant_family,
        best_theme=best_theme,
        consequence=consequence,
    )
    family = next((item for item in THEME_PRIORITY if item in unique), "unclear")
    if family not in unique:
        unique.append(family)
    return family, unique, _theme_clarity(family, unique)


def _outcome_score(
    *,
    is_error: bool,
    is_sharp_best: bool,
    is_strategic: bool,
    primary_family: str,
    delta_w: float,
    sharpness: float | None,
    swing: float | None,
    geometry: list[str],
    dominant_family: str | None,
) -> float:
    if is_error:
        return 0.55 + 0.45 * min(1.0, delta_w / 0.5)
    if is_sharp_best:
        return 0.45 + 0.55 * min(1.0, (sharpness or 0.0) / 0.6)
    if is_strategic:
        return 0.62 if dominant_family or geometry else 0.40
    if primary_family in SPECIAL_THEMES:
        return 0.65 + 0.15 * min(1.0, (sharpness or 0.0) / 0.5)
    if swing is not None:
        return 0.30 + 0.45 * min(1.0, swing / 0.6)
    return 0.35


def _non_obvious_score(
    *,
    is_error: bool,
    is_sharp_best: bool,
    is_strategic: bool,
    sharpness: float | None,
    primary_family: str,
) -> float:
    if is_strategic:
        score = 0.68
        if primary_family in {"prophylaxis", "defence", "king_safety"}:
            score += 0.10
        elif primary_family in STRATEGIC_THEMES:
            score += 0.05
        if sharpness is not None and sharpness > 0.2:
            score += 0.10
        return score
    if is_error:
        score = 0.58 + 0.22 * min(1.0, (sharpness or 0.0) / 0.4)
        if primary_family in (*SPECIAL_THEMES, *STRATEGIC_THEMES):
            score += 0.08
        return score
    if is_sharp_best:
        return 0.62 + 0.33 * min(1.0, (sharpness or 0.0) / 0.5)
    if primary_family == "sacrifice":
        return 0.95
    if primary_family in SPECIAL_THEMES:
        return 0.85
    return 0.55


def _visible_score(
    *,
    is_error: bool,
    is_strategic: bool,
    primary_family: str,
    context: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    consequence: dict[str, Any],
) -> float:
    if consequence["immediate_reversal"]:
        return 0.10
    if context["gives_mate"] or (
        consequence["mate_ply"] is not None and consequence["persistent"]
    ):
        return 0.95
    if is_strategic:
        score = 0.72 if geometry or dominant_family else 0.35
        if consequence["pv_matched_plies"] >= 2:
            score += 0.12
        return score
    visible_moves = bool(
        consequence["pv_matched_plies"] >= 2 or consequence["concrete_plies"]
    )
    if is_error:
        if visible_moves and consequence["persistent"]:
            return 0.90
        if consequence["concrete_plies"]:
            return 0.45
        return 0.30 if consequence["persistent"] else 0.15
    if visible_moves or consequence["mate_ply"] is not None:
        return 0.90 if consequence["persistent"] else 0.55
    if primary_family in SPECIAL_THEMES or geometry or dominant_family:
        return 0.65
    return 0.35


def _component_scores(
    *,
    is_error: bool,
    is_sharp_best: bool,
    is_strategic: bool,
    delta_w: float,
    sharpness: float | None,
    swing: float | None,
    primary_family: str,
    context: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    consequence: dict[str, Any],
) -> dict[str, float]:
    outcome = _outcome_score(
        is_error=is_error,
        is_sharp_best=is_sharp_best,
        is_strategic=is_strategic,
        primary_family=primary_family,
        delta_w=delta_w,
        sharpness=sharpness,
        swing=swing,
        geometry=geometry,
        dominant_family=dominant_family,
    )
    non_obvious = _non_obvious_score(
        is_error=is_error,
        is_sharp_best=is_sharp_best,
        is_strategic=is_strategic,
        sharpness=sharpness,
        primary_family=primary_family,
    )
    visible = _visible_score(
        is_error=is_error,
        is_strategic=is_strategic,
        primary_family=primary_family,
        context=context,
        geometry=geometry,
        dominant_family=dominant_family,
        consequence=consequence,
    )
    return {
        "outcome_relevance": round(min(1.0, max(0.0, outcome)), 4),
        "non_obviousness": round(min(1.0, max(0.0, non_obvious)), 4),
        "visible_consequence": round(min(1.0, max(0.0, visible)), 4),
    }


def _clip_score(components: dict[str, float], penalties: list[dict[str, Any]]) -> float:
    total = (
        0.25 * components["outcome_relevance"]
        + 0.25 * components["non_obviousness"]
        + 0.20 * components["theme_clarity"]
        + 0.20 * components["visible_consequence"]
        + 0.10 * components["verification_stability"]
    )
    total -= sum(float(item["amount"]) for item in penalties)
    return round(min(1.0, max(0.0, total)), 4)


def _has_capture_motif(
    motifs: dict[str, Any],
    context: dict[str, Any],
    dominant_family: str | None,
) -> bool:
    return bool(
        context["gives_mate"]
        or motifs["sacrifice"]
        or motifs["fork"]
        or motifs["double_attack"]
        or context["promotion"]
        or (
            dominant_family is not None
            and dominant_family
            in {"king_safety", "defence", "threat", "piece_activity", "outpost"}
        )
    )


def _recapture_has_independent_motif(
    motifs: dict[str, Any],
    context: dict[str, Any],
    dominant_family: str | None,
) -> bool:
    return bool(
        context["gives_mate"]
        or motifs["fork"]
        or motifs["double_attack"]
        or context["promotion"]
        or dominant_family is not None
    )


def _hard_reasons(
    *,
    is_strategic: bool,
    context: dict[str, Any],
    motifs: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    primary_family: str,
    phase: str,
    sharpness: float | None,
) -> list[str]:
    reasons: list[str] = []
    if context["sole_legal_reply"]:
        reasons.append("forced_reply")
    if context["last_ply"] and not context["gives_mate"]:
        reasons.append("terminal_move_without_consequence")
    if context["immediate_recapture"] and not _recapture_has_independent_motif(
        motifs, context, dominant_family
    ):
        reasons.append("trivial_recapture")
    if context["capture"] and not _has_capture_motif(motifs, context, dominant_family):
        reasons.append("routine_capture")
    if is_strategic and not geometry and dominant_family is None:
        reasons.append("no_clear_strategic_theme")
    if (
        is_strategic
        and phase == "opening"
        and primary_family not in {"prophylaxis", "defence"}
        and (sharpness or 0.0) <= 0.15
    ):
        reasons.append("routine_opening_move")
    return reasons


def _resolve_base(
    ply: dict[str, Any],
    record: dict[str, Any],
    previous_record: dict[str, Any] | None,
    base_candidate: dict[str, Any] | None,
    engine_type_override: str | None,
) -> tuple[dict[str, Any] | None, str, bool]:
    base = base_candidate
    if base is None and engine_type_override is not None:
        base = {"type": engine_type_override, "priority": 0.0}
    elif base is None:
        base = _build_key_move_candidate(ply, record, previous_record)
    is_strategic = base is None or engine_type_override == "strategic_move"
    if engine_type_override is not None:
        engine_type = engine_type_override
    elif base is not None:
        engine_type = str(base["type"])
    else:
        engine_type = "strategic_move"
    return base, engine_type, is_strategic


def _ply_metrics(
    ply: dict[str, Any],
    record: dict[str, Any],
    previous_record: dict[str, Any] | None,
) -> dict[str, Any]:
    mover_w_best = _key_move_mover_win_probability(record["best_eval"], ply["mover"])
    mover_w_played = _key_move_mover_win_probability(
        record["played_eval"], ply["mover"]
    )
    delta_w = max(0.0, mover_w_best - mover_w_played)
    sharpness: float | None = None
    if "second_eval" in record:
        sharpness = max(
            0.0,
            mover_w_best
            - _key_move_mover_win_probability(record["second_eval"], ply["mover"]),
        )
    swing: float | None = None
    if previous_record is not None:
        swing = abs(
            _key_move_white_win_probability(record["played_eval"])
            - _key_move_white_win_probability(previous_record["played_eval"])
        )
    is_sharp_best = delta_w < 0.02 and sharpness is not None and sharpness > 0.30
    return {
        "delta_w": delta_w,
        "sharpness": sharpness,
        "swing": swing,
        "is_error": delta_w >= 0.12,
        "is_sharp_best": is_sharp_best,
    }


def _gates_and_penalties(
    *,
    is_error: bool,
    is_strategic: bool,
    context: dict[str, Any],
    motifs: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    primary_family: str,
    phase: str,
    sharpness: float | None,
    consequence: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    hard = _hard_reasons(
        is_strategic=is_strategic,
        context=context,
        motifs=motifs,
        geometry=geometry,
        dominant_family=dominant_family,
        primary_family=primary_family,
        phase=phase,
        sharpness=sharpness,
    )
    penalties: list[dict[str, Any]] = []
    independent_on_shallow = not is_error and (
        primary_family in SPECIAL_THEMES
        or (is_strategic and (bool(geometry) or dominant_family is not None))
    )
    if consequence["immediate_reversal"] and not independent_on_shallow:
        penalties.append({"code": "transience", "amount": 0.25})
        hard.append("transient_swing")
    elif consequence["reversal_ply"] is not None:
        penalties.append({"code": "transience", "amount": 0.12})
    return hard, penalties


def _assemble_fact(
    *,
    ply: dict[str, Any],
    record: dict[str, Any],
    base: dict[str, Any] | None,
    engine_type: str,
    metrics: dict[str, Any],
    context: dict[str, Any],
    primary_family: str,
    theme_tags: list[str],
    consequence: dict[str, Any],
    components: dict[str, float],
    penalties: list[dict[str, Any]],
    hard: list[str],
    replay: dict[str, Any],
    hce_deltas: dict[str, Any] | None,
    missed_hce_deltas: dict[str, Any] | None,
    initial_depth: int,
    verification_depth: int | None,
) -> dict[str, Any]:
    fact: dict[str, Any] = {
        "ply": ply["ply"],
        "move": ply["san"],
        "analysis_move": record["best_move"],
        "type": engine_type,
        "priority": round(float(base["priority"]), 4) if base else 0.0,
        "delta_w": round(metrics["delta_w"], 4),
        "best_eval": dict(record["best_eval"]),
        "played_eval": dict(record["played_eval"]),
        "context": context,
        "theme_family": primary_family,
        "theme_tags": theme_tags,
        "sequence_id": f"sequence:{ply['ply']}",
        "initiating_ply": ply["ply"],
        "role": "standalone",
        "eligible_as_primary": True,
        "consequence": consequence,
        "clip_score": _clip_score(components, penalties),
        "score_components": components,
        "penalties": penalties,
        "rejection_reasons": [],
        "initial_depth": initial_depth,
        "verification_depth": verification_depth,
        "replay": replay,
        "_hard_reasons": hard,
        "_quality_reasons": [],
    }
    if metrics["sharpness"] is not None:
        fact["sharpness"] = round(metrics["sharpness"], 4)
    if metrics["swing"] is not None:
        fact["swing"] = round(metrics["swing"], 4)
    if "score_cp" in record["best_eval"] and "score_cp" in record["played_eval"]:
        change = record["best_eval"]["score_cp"] - record["played_eval"]["score_cp"]
        if ply["mover"] == "black":
            change = -change
        fact["nnue_eval_change_cp"] = round(change, 2)
    if hce_deltas is not None:
        fact["hce_deltas"] = dict(hce_deltas)
    if missed_hce_deltas is not None:
        fact["missed_hce_deltas"] = dict(missed_hce_deltas)
    return fact


def _theme_and_components(
    *,
    is_error: bool,
    is_strategic: bool,
    is_sharp_best: bool,
    context: dict[str, Any],
    motifs: dict[str, Any],
    geometry: list[str],
    dominant_family: str | None,
    best_theme: str | None,
    consequence: dict[str, Any],
    delta_w: float,
    sharpness: float | None,
    swing: float | None,
) -> tuple[str, list[str], float, dict[str, float]]:
    family, tags, clarity = _classify_themes(
        is_error=is_error,
        is_strategic=is_strategic,
        is_sharp_best=is_sharp_best,
        context=context,
        motifs=motifs,
        geometry=geometry,
        dominant_family=dominant_family,
        best_theme=best_theme,
        consequence=consequence,
    )
    components = _component_scores(
        is_error=is_error,
        is_sharp_best=is_sharp_best,
        is_strategic=is_strategic,
        delta_w=delta_w,
        sharpness=sharpness,
        swing=swing,
        primary_family=family,
        context=context,
        geometry=geometry,
        dominant_family=dominant_family,
        consequence=consequence,
    )
    components["theme_clarity"] = clarity
    components["verification_stability"] = 0.5
    return family, tags, clarity, components


def _evaluate_fact(
    parsed: dict[str, Any],
    records: list[dict[str, Any]],
    contexts: list[dict[str, Any]],
    index: int,
    *,
    hce_deltas: dict[str, Any] | None,
    missed_hce_deltas: dict[str, Any] | None,
    base_candidate: dict[str, Any] | None = None,
    engine_type_override: str | None = None,
    initial_depth: int = 12,
    verification_depth: int | None = None,
) -> dict[str, Any]:
    ply = parsed["plies"][index]
    record = records[index]
    previous_record = records[index - 1] if index > 0 else None
    base, engine_type, is_strategic = _resolve_base(
        ply, record, previous_record, base_candidate, engine_type_override
    )
    metrics = _ply_metrics(ply, record, previous_record)
    delta_w = metrics["delta_w"]
    sharpness = metrics["sharpness"]
    is_error = metrics["is_error"]
    context = contexts[index]
    before = chess.Board(ply["before_fen"])
    after = chess.Board(ply["after_fen"])
    move = chess.Move.from_uci(ply["uci"])
    mover_color = chess.WHITE if ply["mover"] == "white" else chess.BLACK
    motifs = _move_motifs(before, after, move, mover_color)
    geometry = _geometry_purposes(before, after, move, mover_color, motifs)
    dominant = _dominant_hce_feature(hce_deltas, ply["mover"])
    dominant_family = _dominant_family(dominant, capture=context["capture"])
    missed_dominant = _best_hce_feature(missed_hce_deltas, ply["mover"])
    best_theme = _best_move_theme(
        before, record["best_move"], ply["mover"], missed_dominant
    )
    consequence = _consequence_assessment(
        parsed, records, contexts, index, is_error=is_error
    )
    primary_family, theme_tags, theme_clarity, components = _theme_and_components(
        is_error=is_error,
        is_strategic=is_strategic,
        is_sharp_best=metrics["is_sharp_best"],
        context=context,
        motifs=motifs,
        geometry=geometry,
        dominant_family=dominant_family,
        best_theme=best_theme,
        consequence=consequence,
        delta_w=delta_w,
        sharpness=sharpness,
        swing=metrics["swing"],
    )
    hard, penalties = _gates_and_penalties(
        is_error=is_error,
        is_strategic=is_strategic,
        context=context,
        motifs=motifs,
        geometry=geometry,
        dominant_family=dominant_family,
        primary_family=primary_family,
        phase=_key_move_phase(after),
        sharpness=sharpness,
        consequence=consequence,
    )
    replay = {
        "mover": ply["mover"],
        "geometry": geometry,
        "dominant_hce": list(dominant) if dominant else None,
        "best_theme": best_theme,
        "is_error": is_error,
        "is_sharp_best": metrics["is_sharp_best"],
        "is_strategic": is_strategic,
        "theme_clarity": theme_clarity,
    }
    return _assemble_fact(
        ply=ply,
        record=record,
        base=base,
        engine_type=engine_type,
        metrics=metrics,
        context=context,
        primary_family=primary_family,
        theme_tags=theme_tags,
        consequence=consequence,
        components=components,
        penalties=penalties,
        hard=hard,
        replay=replay,
        hce_deltas=hce_deltas,
        missed_hce_deltas=missed_hce_deltas,
        initial_depth=initial_depth,
        verification_depth=verification_depth,
    )


def _quality_reasons(fact: dict[str, Any]) -> list[str]:
    components = fact["score_components"]
    reasons: list[str] = []
    if fact["clip_score"] < CLIP_THRESHOLD:
        reasons.append("below_clip_threshold")
    if components["non_obviousness"] < NON_OBVIOUS_THRESHOLD:
        reasons.append("low_non_obviousness")
    if components["theme_clarity"] < THEME_CLARITY_THRESHOLD:
        reasons.append("low_theme_clarity")
    if components["visible_consequence"] < CONSEQUENCE_THRESHOLD:
        reasons.append("weak_consequence")
    return reasons


def _finalize_fact(fact: dict[str, Any]) -> None:
    quality = _quality_reasons(fact)
    fact["_quality_reasons"] = quality
    reasons = list(dict.fromkeys([*fact["_hard_reasons"], *quality]))
    fact["rejection_reasons"] = reasons
    fact["qualified"] = not reasons
    fact["verification_stability"] = fact["score_components"]["verification_stability"]


def _sequence_matches(
    root_record: dict[str, Any],
    plies: list[dict[str, Any]],
    root_index: int,
    target_index: int,
) -> bool:
    if target_index <= root_index or target_index - root_index > CONSEQUENCE_LIMIT:
        return False
    played_pv = list(root_record.get("played_pv", []))[:CONSEQUENCE_LIMIT]
    actual = [plies[i]["uci"] for i in range(root_index + 1, target_index + 1)]
    return (
        bool(actual)
        and len(actual) <= len(played_pv)
        and played_pv[: len(actual)] == actual
    )


def _can_initiate_sequence(fact: dict[str, Any]) -> bool:
    replay = fact["replay"]
    return bool(
        not fact["_hard_reasons"]
        and not replay["is_error"]
        and replay["theme_clarity"] >= 0.60
        and (
            fact["theme_family"] in SPECIAL_THEMES
            or fact["theme_family"] == "only_move_defence"
            or fact["type"] == "brilliant_only_move"
        )
    )


def _apply_sequences(
    facts: list[dict[str, Any]],
    records: list[dict[str, Any]],
    plies: list[dict[str, Any]],
) -> None:
    initiators = sorted(
        (fact for fact in facts if _can_initiate_sequence(fact)),
        key=lambda item: item["ply"],
    )
    for fact in facts:
        target_index = fact["ply"] - 1
        root: dict[str, Any] | None = None
        for candidate_root in initiators:
            root_index = candidate_root["ply"] - 1
            if root_index >= target_index:
                break
            if _sequence_matches(records[root_index], plies, root_index, target_index):
                root = candidate_root
                break
        if root is None or root["ply"] == fact["ply"]:
            if fact["theme_family"] in SPECIAL_THEMES:
                fact["role"] = "initiating"
            continue
        fact["sequence_id"] = root["sequence_id"]
        fact["initiating_ply"] = root["ply"]
        fact["role"] = "consequence"
        fact["eligible_as_primary"] = False
        root["role"] = "initiating"
        if fact["context"]["capture"] or fact["context"]["material_delta"] > 0:
            fact["_hard_reasons"].append("automatic_payoff")


def _split_facts(facts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    for fact in facts:
        fact.pop("_hard_reasons", None)
        fact.pop("_quality_reasons", None)
        fact.pop("replay", None)
    qualified = sorted(
        (fact for fact in facts if fact["qualified"]),
        key=lambda item: (-item["clip_score"], item["ply"], item["sequence_id"]),
    )
    rejected = sorted(
        (fact for fact in facts if not fact["qualified"]),
        key=lambda item: (-item["clip_score"], item["ply"], item["sequence_id"]),
    )
    return {"candidates": qualified, "rejected": rejected}


async def build_explained_candidates(
    parsed: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    depth: int = 12,
    include_hce: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    """Select explained candidates from already-computed depth evidence."""
    contexts = _build_contexts(parsed, records)
    plies = parsed["plies"]
    prelim: list[tuple[int, dict[str, Any] | None]] = []
    for index, ply in enumerate(plies):
        previous_record = records[index - 1] if index > 0 else None
        base = _build_key_move_candidate(ply, records[index], previous_record)
        if base is not None:
            prelim.append((index, base))
            continue
        context = contexts[index]
        if context["capture"] and not context["last_ply"]:
            prelim.append((index, {"type": "tactical_capture", "priority": 0.0}))
            continue
        if context["sole_legal_reply"] or context["last_ply"] or context["game_ending"]:
            continue
        mover_w_best = _key_move_mover_win_probability(
            records[index]["best_eval"], ply["mover"]
        )
        mover_w_played = _key_move_mover_win_probability(
            records[index]["played_eval"], ply["mover"]
        )
        if max(0.0, mover_w_best - mover_w_played) <= 0.03:
            prelim.append((index, None))
    skeletons = [{"ply": plies[index]["ply"]} for index, _ in prelim]
    if include_hce and skeletons:
        await _attach_key_move_hce(parsed, records, skeletons)
    hce_by_ply: dict[int, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {}
    if include_hce:
        for skeleton in skeletons:
            hce_by_ply[skeleton["ply"]] = (
                skeleton.get("hce_deltas"),
                skeleton.get("missed_hce_deltas"),
            )
    facts: list[dict[str, Any]] = []
    for index, base in prelim:
        ply_number = plies[index]["ply"]
        hce_deltas, missed_hce = hce_by_ply.get(ply_number, (None, None))
        fact = _evaluate_fact(
            parsed,
            records,
            contexts,
            index,
            hce_deltas=hce_deltas,
            missed_hce_deltas=missed_hce,
            base_candidate=base,
            initial_depth=depth,
        )
        facts.append(fact)
    _apply_sequences(facts, records, plies)
    for fact in facts:
        _finalize_fact(fact)
    return _split_facts(facts)


async def _analyse_verified_positions(
    fens: set[str], depth: int
) -> dict[str, list[chess.engine.InfoDict]]:
    unique: dict[str, chess.Board] = {}
    for fen in fens:
        board = chess.Board(fen)
        key = board.fen()
        if key not in unique:
            unique[key] = board
    keys = list(unique)
    analyses = await _analyse_key_move_positions([unique[key] for key in keys], depth)
    return dict(zip(keys, analyses, strict=True))


def _verified_root_record(
    ply: dict[str, Any],
    analyses: dict[str, list[chess.engine.InfoDict]],
) -> dict[str, Any]:
    before_fen = chess.Board(ply["before_fen"]).fen()
    after_fen = chess.Board(ply["after_fen"]).fen()
    before_info = analyses.get(before_fen, [])
    if not before_info:
        raise RuntimeError(f"No verification analysis for ply {ply['ply']}.")
    before_terminal_placeholder = chess.Board(ply["before_fen"])
    measured_count = before_terminal_placeholder.legal_moves.count()
    best_scored = _score_search_info(before_info[0], chess.WHITE)
    record: dict[str, Any] = {
        "ply": ply["ply"],
        "best_move": best_scored["pv"][0],
        "best_eval": _key_move_eval(best_scored),
        "best_pv": best_scored["pv"][:PV_LIMIT],
        "legal_moves": measured_count,
    }
    if len(before_info) >= 2:
        second_scored = _score_search_info(before_info[1], chess.WHITE)
        record["second_eval"] = _key_move_eval(second_scored)
        record["second_pv"] = second_scored["pv"][:PV_LIMIT]
    after_info = analyses.get(after_fen, [])
    if after_info:
        played_scored = _score_search_info(after_info[0], chess.WHITE)
        record["played_eval"] = _key_move_eval(played_scored)
        record["played_pv"] = played_scored["pv"][:PV_LIMIT]
    else:
        record["played_eval"] = terminal_eval(
            chess.Board(ply["after_fen"]), ply["mover"]
        )
    return record


def _key_move_eval(scored: dict[str, Any]) -> dict[str, Any]:
    if scored["mate_in"] is not None:
        return {"mate_in": scored["mate_in"]}
    return {"score_cp": scored["centipawns"]}


def _verified_played_eval(
    ply: dict[str, Any], analyses: dict[str, list[chess.engine.InfoDict]]
) -> dict[str, Any]:
    after_fen = chess.Board(ply["after_fen"]).fen()
    after_info = analyses.get(after_fen, [])
    if not after_info:
        return terminal_eval(chess.Board(ply["after_fen"]), ply["mover"])
    return _key_move_eval(_score_search_info(after_info[0], chess.WHITE))


def _verification_state(
    previous: dict[str, Any], updated: dict[str, Any]
) -> tuple[str, float]:
    old_delta = float(previous.get("delta_w", 0.0))
    new_delta = float(updated["delta_w"])
    old_sharp = previous.get("sharpness")
    new_sharp = updated.get("sharpness")
    old_consequence = previous.get("consequence", {})
    new_consequence = updated["consequence"]
    if old_delta >= 0.12:
        if new_delta < max(0.06, old_delta * 0.4):
            return "disappeared", 0.0
        if new_delta < old_delta * 0.65:
            return "weakened", 0.35
        if new_consequence["immediate_reversal"] and not old_consequence.get(
            "immediate_reversal"
        ):
            return "disappeared", 0.0
        return "confirmed", 1.0
    old_sharp_value = float(old_sharp) if isinstance(old_sharp, (int, float)) else 0.0
    new_sharp_value = float(new_sharp) if isinstance(new_sharp, (int, float)) else 0.0
    old_sharp_claim = old_delta < 0.02 and old_sharp_value > 0.30
    if old_sharp_claim:
        if new_delta >= 0.10 or new_sharp_value < max(0.15, old_sharp_value * 0.5):
            return "disappeared", 0.0
        if new_delta > 0.04 or new_sharp_value < old_sharp_value * 0.75:
            return "weakened", 0.35
        return "confirmed", 1.0
    strategy = (
        bool(previous.get("replay", {}).get("is_strategic"))
        or previous.get("type") == "strategic_move"
    )
    if strategy:
        if new_delta > 0.08:
            return "disappeared", 0.0
        if new_delta > 0.04:
            return "weakened", 0.35
        return "confirmed", 1.0
    old_swing = previous.get("swing")
    new_swing = updated.get("swing")
    if (
        isinstance(old_swing, (int, float))
        and isinstance(new_swing, (int, float))
        and old_swing >= 0.12
        and new_swing < max(0.12, old_swing * 0.5)
    ):
        return "weakened", 0.35
    return "confirmed", 1.0


def _recompute_after_verification(
    fact: dict[str, Any], previous: dict[str, Any]
) -> None:
    state, stability = _verification_state(previous, fact)
    fact["initial_clip_score"] = previous.get("clip_score")
    fact["score_components"]["verification_stability"] = stability
    if state == "weakened":
        fact["penalties"].append({"code": "verification_weak", "amount": 0.15})
    elif state == "disappeared":
        fact["penalties"].append({"code": "verification_disappeared", "amount": 0.35})
        fact["_hard_reasons"].append("verification_unconfirmed")
    fact["clip_score"] = _clip_score(fact["score_components"], fact["penalties"])


def _verification_positions(
    parsed: dict[str, Any], candidates: list[dict[str, Any]]
) -> tuple[dict[int, int], set[str], list[int]]:
    plies = parsed["plies"]
    by_ply = {ply["ply"]: index for index, ply in enumerate(plies)}
    needed_fens: set[str] = set()
    root_indices: list[int] = []
    for candidate in candidates:
        ply_number = int(candidate["ply"])
        if ply_number not in by_ply:
            raise ValueError(f"candidate ply {ply_number} is outside the game")
        index = by_ply[ply_number]
        root_indices.append(index)
        needed_fens.update((plies[index]["before_fen"], plies[index]["after_fen"]))
        for offset in range(1, CONSEQUENCE_LIMIT + 1):
            if index + offset >= len(plies):
                break
            needed_fens.add(plies[index + offset]["after_fen"])
    return by_ply, needed_fens, root_indices


def _apply_verification_analyses(
    parsed: dict[str, Any],
    records: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    by_ply: dict[int, int],
    analyses: dict[str, list[chess.engine.InfoDict]],
) -> list[dict[str, Any]]:
    plies = parsed["plies"]
    verified_records = [dict(record) for record in records]
    for candidate in candidates:
        index = by_ply[int(candidate["ply"])]
        verified_records[index] = _verified_root_record(plies[index], analyses)
        for offset in range(1, CONSEQUENCE_LIMIT + 1):
            following = index + offset
            if following >= len(plies):
                break
            verified_records[following] = dict(verified_records[following])
            verified_records[following]["played_eval"] = _verified_played_eval(
                plies[following], analyses
            )
    return verified_records


def _verified_facts(
    parsed: dict[str, Any],
    verified_records: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    root_indices: list[int],
    *,
    verification_depth: int,
    include_hce: bool,
) -> list[dict[str, Any]]:
    contexts = _build_contexts(parsed, verified_records)
    previous_by_ply = {int(candidate["ply"]): candidate for candidate in candidates}
    facts: list[dict[str, Any]] = []
    for index in sorted(set(root_indices)):
        previous = previous_by_ply[parsed["plies"][index]["ply"]]
        hce_deltas = previous.get("hce_deltas") if include_hce else None
        missed_hce = previous.get("missed_hce_deltas") if include_hce else None
        fact = _evaluate_fact(
            parsed,
            verified_records,
            contexts,
            index,
            hce_deltas=hce_deltas,
            missed_hce_deltas=missed_hce,
            engine_type_override=previous["type"],
            initial_depth=int(previous.get("initial_depth", 12)),
            verification_depth=verification_depth,
        )
        _recompute_after_verification(fact, previous)
        facts.append(fact)
    return facts


async def verify_explained_candidates(
    parsed: dict[str, Any],
    records: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    *,
    verification_depth: int,
    include_hce: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    """Reanalyze only shortlisted candidate positions and recalculate claims."""
    if not candidates:
        return {"candidates": [], "rejected": []}
    by_ply, needed_fens, root_indices = _verification_positions(parsed, candidates)
    analyses = await _analyse_verified_positions(needed_fens, verification_depth)
    verified_records = _apply_verification_analyses(
        parsed, records, candidates, by_ply, analyses
    )
    facts = _verified_facts(
        parsed,
        verified_records,
        candidates,
        root_indices,
        verification_depth=verification_depth,
        include_hce=include_hce,
    )
    _apply_sequences(facts, verified_records, parsed["plies"])
    for fact in facts:
        _finalize_fact(fact)
    return _split_facts(facts)


def select_mcp_verification_subset(
    candidates: list[dict[str, Any]], limit: int = MCP_VERIFY_LIMIT
) -> list[dict[str, Any]]:
    """Keep the strongest preliminary clips plus linked initiators."""
    selected: list[dict[str, Any]] = []
    seen: set[int] = set()
    for candidate in candidates[:limit]:
        ply = int(candidate["ply"])
        if ply not in seen:
            selected.append(candidate)
            seen.add(ply)
    by_ply = {int(candidate["ply"]): candidate for candidate in candidates}
    for candidate in candidates[:limit]:
        initiator = int(candidate.get("initiating_ply", candidate["ply"]))
        root = by_ply.get(initiator)
        if root is not None and initiator not in seen:
            selected.append(root)
            seen.add(initiator)
    return selected
