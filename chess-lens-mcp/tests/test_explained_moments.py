"""Unit and guarded real-engine tests for explained-moment evidence."""

from __future__ import annotations

import json
import pathlib
import shutil
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import chess
import chess.engine
import pytest

from chess_lens_mcp.explained_moments import (
    CLIP_THRESHOLD,
    _analyse_verified_positions,
    _best_hce_feature,
    _build_contexts,
    _clip_score,
    _dominant_hce_feature,
    _split_facts,
    _verification_state,
    build_explained_candidates,
    verify_explained_candidates,
)
from chess_lens_mcp.key_moves import (
    _build_key_move_candidate,
    _select_key_move_candidates,
    build_explained_moment_evidence,
    verify_explained_moment_evidence,
)
from chess_lens_mcp.parsing import parse_pgn_game
from chess_lens_mcp.tools import mcp

STOCKFISH_BIN = next(
    (
        path
        for path in (
            "/usr/games/stockfish",
            "/usr/local/bin/stockfish",
            shutil.which("stockfish"),
        )
        if path and pathlib.Path(path).exists()
    ),
    None,
)
needs_stockfish = pytest.mark.skipif(
    STOCKFISH_BIN is None, reason="Stockfish binary not found"
)

QXF6_EXCERPT = """[Result "*"]
[SetUp "1"]
[FEN "r3k1nr/pppq3p/2npbpp1/3N4/2P5/1P4P1/PQ2PP1P/R3KBNR w KQkq - 0 11"]

11. Qxf6 Nxf6 12. Nxf6+ Kf7 13. Nxd7 Nb4 14. Kd2 *
"""
F3_EXCERPT = """[Result "*"]
[SetUp "1"]
[FEN "4r1k1/p3r1p1/3q1n1p/2p5/2PpB3/1P1Q3P/P4PP1/3RR1K1 w - - 1 26"]

26. f3 Qg3 27. Qc2 a5 28. Re2 Kf8 29. a3 *
"""
A5_EXCERPT = """[Result "*"]
[SetUp "1"]
[FEN "8/p3k2p/6p1/2PBn3/Pp3R2/6P1/3K4/6r1 b - - 0 47"]

47... a5 48. Re4 Kf6 49. c6 Rxg3 50. Rd4 Rc3 *
"""
NXF3_EXCERPT = """[Result "*"]
[SetUp "1"]
[FEN "1r1r4/pp2ppkp/3q1np1/2p1N1P1/8/1P2Pb2/PQ1P1P1P/R1R3K1 w - - 0 20"]

20. Nxf3 Qd5 21. gxf6+ exf6 22. Ne1 Rd6 23. d3 *
"""


def _white_cp(mover: str, mover_cp: int) -> int:
    return mover_cp if mover == "white" else -mover_cp


def _eval_pair(mover: str, best_mover_cp: int, played_mover_cp: int) -> dict[str, Any]:
    return {
        "best_eval": {"score_cp": _white_cp(mover, best_mover_cp)},
        "played_eval": {"score_cp": _white_cp(mover, played_mover_cp)},
        "second_eval": {"score_cp": _white_cp(mover, -200)},
    }


def _records_for(
    pgn: str, overrides: dict[int, dict[str, Any]] | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    parsed = parse_pgn_game(pgn)
    plies = parsed["plies"]
    records: list[dict[str, Any]] = []
    for index, ply in enumerate(plies):
        following = [item["uci"] for item in plies[index + 1 : index + 7]]
        records.append(
            {
                "ply": ply["ply"],
                "best_move": ply["uci"],
                "best_eval": {"score_cp": 0},
                "second_eval": {"score_cp": -200 if ply["mover"] == "white" else 200},
                "played_eval": {"score_cp": 0},
                "best_pv": [ply["uci"], *following],
                "second_pv": [],
                "played_pv": following,
                "legal_moves": chess.Board(ply["before_fen"]).legal_moves.count(),
            }
        )
    for ply_number, changes in (overrides or {}).items():
        records[ply_number - 1].update(changes)
    return parsed, records


def _context_records(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "legal_moves": chess.Board(ply["before_fen"]).legal_moves.count(),
        }
        for ply in parsed["plies"]
    ]


def _try_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _tool_data(result: Any) -> Any:
    for attribute in ("structuredContent", "data", "structured_content"):
        value = getattr(result, attribute, None)
        if value is not None:
            return value
    for block in getattr(result, "content", []):
        text = getattr(block, "text", None)
        parsed = _try_json(text) if isinstance(text, str) else None
        if parsed is not None:
            return parsed
    return result


class TestRicherEvidenceAndContext:
    def test_context_helpers_cover_captures_recaptures_and_promotion(self):
        pgn = (
            '[Result "*"]\n\n1. h4 g5 2. hxg5 h6 3. gxh6 Nf6 4. h7 Ng8 5. hxg8=Q Rxg8 *'
        )
        parsed = parse_pgn_game(pgn)
        contexts = _build_contexts(parsed, _context_records(parsed))
        assert contexts[2]["capture"] is True
        assert contexts[2]["capture_square"] == "g5"
        assert contexts[8]["promotion"] is True
        assert contexts[8]["capture"] is True
        assert contexts[8]["material_delta"] == 11
        assert contexts[9]["immediate_recapture"] is True
        assert contexts[9]["capture_square"] == "g8"
        assert contexts[9]["material_delta"] == 9

    def test_context_helpers_cover_en_passant_castling_check_and_terminal(self):
        ep_pgn = '[Result "*"]\n\n1. e4 a6 2. e5 d5 3. exd6 *'
        ep_parsed = parse_pgn_game(ep_pgn)
        ep = _build_contexts(ep_parsed, _context_records(ep_parsed))
        assert ep[4]["capture"] is True
        assert ep[4]["en_passant"] is True
        assert ep[4]["capture_square"] == "d6"
        assert ep[4]["material_delta"] == 1

        castle_pgn = '[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. O-O *'
        castle_parsed = parse_pgn_game(castle_pgn)
        castle = _build_contexts(castle_parsed, _context_records(castle_parsed))
        assert castle[6]["castling"] is True

        mate_pgn = '[Result "0-1"]\n\n1. f3 e5 2. g4 Qh4# 0-1\n'
        mate_parsed = parse_pgn_game(mate_pgn)
        mate = _build_contexts(mate_parsed, _context_records(mate_parsed))
        last = mate[-1]
        assert last["gives_check"] is True
        assert last["gives_mate"] is True
        assert last["game_ending"] is True
        assert last["last_ply"] is True

        forced_pgn = '[Result "*"]\n\n1. e4 e5 2. Qh5 Nc6 3. Qxf7+ Kxf7 *'
        forced_parsed = parse_pgn_game(forced_pgn)
        forced = _build_contexts(forced_parsed, _context_records(forced_parsed))
        assert forced[5]["sole_legal_reply"] is True

    @pytest.mark.asyncio
    async def test_public_build_and_verify_reuse_existing_analysis(self):
        pgn = '[Result "*"]\n\n1. d4 d5 *'
        lines = [
            {
                "score": chess.engine.PovScore(chess.engine.Cp(100), chess.WHITE),
                "pv": [chess.Move.from_uci("e2e4")],
            },
            {
                "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                "pv": [chess.Move.from_uci("d2d4")],
            },
        ]
        engine = MagicMock()
        engine.configure = AsyncMock()
        engine.quit = AsyncMock()
        engine.analyse = AsyncMock(return_value=lines)
        hce = AsyncMock(return_value=["Final evaluation +0.10"] * 3)
        with (
            patch(
                "chess.engine.popen_uci", new=AsyncMock(return_value=(None, engine))
            ) as popen,
            patch("chess_lens_mcp.engine.StockfishEngine.run_hce_batch", new=hce),
        ):
            parsed, records, explained = await build_explained_moment_evidence(
                pgn, depth=8
            )
        assert popen.await_count == 1
        assert engine.analyse.await_count == 3
        assert explained["candidates"] or explained["rejected"]
        verified = await verify_explained_moment_evidence(
            parsed, records, [], verification_depth=10
        )
        assert verified == {"candidates": [], "rejected": []}


class TestTrivialityAndSequences:
    @pytest.mark.asyncio
    async def test_obvious_recapture_is_rejected_but_default_candidate_survives(self):
        parsed, records = _records_for(
            '[Result "*"]\n\n1. e4 d5 2. Nc3 dxe4 3. Nxe4 *',
            {
                5: {
                    "best_eval": {"score_cp": 200},
                    "played_eval": {"score_cp": 200},
                    "second_eval": {"score_cp": -200},
                }
            },
        )
        default = _build_key_move_candidate(parsed["plies"][4], records[4], records[3])
        assert default is not None
        assert default["type"] == "brilliant_only_move"
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        assert all(item["ply"] != 5 for item in explained["candidates"])
        recapture = next(item for item in explained["rejected"] if item["ply"] == 5)
        assert "trivial_recapture" in recapture["rejection_reasons"]
        assert recapture["context"]["immediate_recapture"] is True

    @pytest.mark.asyncio
    async def test_counterintuitive_capture_with_fork_is_retained(self):
        parsed, records = _records_for(
            '[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 3. Nxe5 Qe7 4. Nxc6 *',
            {
                5: _eval_pair("white", 200, 200),
                6: {"played_eval": {"score_cp": 200}},
                7: {"played_eval": {"score_cp": 200}},
            },
        )
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        item = next(
            (
                candidate
                for candidate in explained["candidates"]
                if candidate["ply"] == 5
            ),
            None,
        )
        assert item is not None
        assert item["context"]["capture"] is True
        assert "fork" in item["theme_tags"]
        assert "routine_capture" not in item["rejection_reasons"]

    @pytest.mark.asyncio
    async def test_initiating_sacrifice_precedes_later_queen_collection(self):
        overrides: dict[int, dict[str, Any]] = {
            ply_number: {"played_eval": {"score_cp": 150}} for ply_number in range(2, 8)
        }
        overrides[1] = _eval_pair("white", 180, 180)
        overrides[5] = _eval_pair("white", 300, 300)
        parsed, records = _records_for(QXF6_EXCERPT, overrides)
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        sacrifice = next(item for item in explained["candidates"] if item["ply"] == 1)
        assert sacrifice["theme_family"] == "sacrifice"
        assert sacrifice["initiating_ply"] == 1
        assert sacrifice["eligible_as_primary"] is True
        collected = next(item for item in explained["rejected"] if item["ply"] == 5)
        assert "automatic_payoff" in collected["rejection_reasons"]
        assert collected["initiating_ply"] == 1


class TestScoringStrategyAndConsequences:
    @pytest.mark.asyncio
    async def test_durable_error_with_visible_mate_qualifies(self):
        parsed, records = _records_for(
            '[Result "0-1"]\n\n1. f3 e5 2. g4 Qh4# 0-1\n',
            {
                3: {
                    "best_move": "e2e4",
                    **_eval_pair("white", 100, -500),
                },
                4: {
                    "best_eval": {"mate_in": -1},
                    "played_eval": {"mate_in": -1},
                },
            },
        )
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        item = next(
            candidate for candidate in explained["candidates"] if candidate["ply"] == 3
        )
        assert item["consequence"]["mate_ply"] == 4
        assert item["consequence"]["persistent"] is True
        assert item["score_components"]["visible_consequence"] >= 0.8

    @pytest.mark.asyncio
    async def test_immediately_reversed_error_is_rejected_as_transient(self):
        pgn = '[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 *'
        parsed, records = _records_for(
            pgn,
            {
                5: {"best_move": "f1c4", **_eval_pair("white", 100, -400)},
            },
        )
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        rejected = next(item for item in explained["rejected"] if item["ply"] == 5)
        assert rejected["consequence"]["reversal_ply"] == 6
        assert rejected["consequence"]["immediate_reversal"] is True
        assert "transient_swing" in rejected["rejection_reasons"]
        assert any(penalty["code"] == "transience" for penalty in rejected["penalties"])

    @pytest.mark.asyncio
    async def test_quiet_prophylactic_move_is_a_strategic_candidate(self):
        parsed, records = _records_for(F3_EXCERPT)
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        item = next(
            candidate for candidate in explained["candidates"] if candidate["ply"] == 1
        )
        assert item["type"] == "strategic_move"
        assert item["theme_family"] == "prophylaxis"
        assert "defence" in item["theme_tags"]
        assert item["delta_w"] <= 0.03

    @pytest.mark.asyncio
    async def test_generic_equal_material_mistake_is_not_a_plan(self):
        parsed, records = _records_for(
            F3_EXCERPT,
            {
                1: {
                    "best_move": "g1h1",
                    **_eval_pair("white", 0, -220),
                }
            },
        )
        explained = await build_explained_candidates(parsed, records, include_hce=False)
        rejected = next(item for item in explained["rejected"] if item["ply"] == 1)
        assert rejected["theme_family"] == "evaluation_swing"
        assert "low_theme_clarity" in rejected["rejection_reasons"]
        assert "weak_consequence" in rejected["rejection_reasons"]

    def test_dominant_hce_uses_mover_perspective_and_requires_positive_shift(self):
        white_hce = {
            "total": 0.4,
            "King_safety": 0.25,
            "Mobility": -0.05,
            "Pawns": -0.05,
        }
        black_hce = {
            "total": -0.4,
            "King_safety": -0.25,
            "Mobility": 0.05,
            "Pawns": 0.05,
        }
        assert _dominant_hce_feature(white_hce, "white") == ("King_safety", 0.25)
        assert _dominant_hce_feature(black_hce, "black") == ("King_safety", 0.25)
        assert _dominant_hce_feature({"King_safety": -0.25}, "white") is None
        assert (
            _dominant_hce_feature({"King_safety": 0.10, "Mobility": 0.10}, "white")
            is None
        )
        assert _best_hce_feature(
            {"total": -0.22, "King_safety": -0.20, "Mobility": 0.02}, "white"
        ) == ("King_safety", 0.20)

    def test_clip_score_is_bounded_and_orders_ties_by_ply(self):
        strong = {
            "ply": 9,
            "clip_score": 0.8,
            "qualified": True,
            "sequence_id": "sequence:9",
        }
        weak = {
            "ply": 3,
            "clip_score": 0.8,
            "qualified": True,
            "sequence_id": "sequence:3",
        }
        split = _split_facts([dict(strong), dict(weak)])
        assert [item["ply"] for item in split["candidates"]] == [3, 9]
        score = _clip_score(
            {
                "outcome_relevance": 1.0,
                "non_obviousness": 1.0,
                "theme_clarity": 1.0,
                "visible_consequence": 1.0,
                "verification_stability": 1.0,
            },
            [{"code": "test", "amount": 0.25}],
        )
        assert score == pytest.approx(0.75)
        assert 0.0 <= score <= 1.0
        assert CLIP_THRESHOLD == 0.60

    def test_default_selector_still_uses_commentary_phase_reservation(self):
        candidates = [
            {
                "ply": 5,
                "_priority": 4.0,
                "_phase": "opening",
                "tags": ["positional_shift"],
            },
            {
                "ply": 2,
                "_priority": 3.0,
                "_phase": "middlegame",
                "tags": ["positional_shift"],
            },
            {"ply": 3, "_priority": 10.0, "_phase": "opening"},
        ]
        selected = _select_key_move_candidates(candidates, ply_count=6)
        assert [item["ply"] for item in selected] == [2, 5]


class TestTargetedVerification:
    @pytest.mark.asyncio
    async def test_verification_reanalyzes_only_needed_unique_positions(self):
        parsed, _ = _records_for(F3_EXCERPT)
        target_index = 0
        plies = parsed["plies"]
        fens = {plies[target_index]["before_fen"], plies[target_index]["after_fen"]}
        for offset in range(1, 7):
            if target_index + offset < len(plies):
                fens.add(plies[target_index + offset]["after_fen"])
        # Every following after-FEN is already a later pre-move FEN, so add one
        # duplicate spelling to prove canonical deduplication.
        fens.add(chess.Board(plies[target_index]["before_fen"]).fen())
        captured: dict[str, Any] = {}

        async def fake_analyse(boards, depth):
            captured["boards"] = boards
            captured["depth"] = depth
            return [[] for _ in boards]

        with patch(
            "chess_lens_mcp.explained_moments._analyse_key_move_positions",
            new=fake_analyse,
        ):
            analyses = await _analyse_verified_positions(fens, 18)
        assert len(captured["boards"]) == len(analyses)
        assert len(captured["boards"]) == 8
        assert captured["depth"] == 18

    def test_low_swing_tactical_claim_is_not_weakened_by_absolute_floor(self):
        previous = {
            "type": "tactical_capture",
            "delta_w": 0.0,
            "sharpness": 0.004,
            "swing": 0.0195,
            "consequence": {"immediate_reversal": False},
        }
        updated = {
            "delta_w": 0.0,
            "sharpness": 0.004,
            "swing": 0.012,
            "consequence": {"immediate_reversal": False},
        }
        assert _verification_state(previous, updated) == ("confirmed", 1.0)

    def test_meaningful_swing_collapse_is_marked_weakened(self):
        previous = {
            "type": "tactical_capture",
            "delta_w": 0.0,
            "sharpness": 0.1,
            "swing": 0.30,
            "consequence": {"immediate_reversal": False},
        }
        updated = {
            "delta_w": 0.0,
            "sharpness": 0.1,
            "swing": 0.05,
            "consequence": {"immediate_reversal": False},
        }
        assert _verification_state(previous, updated) == ("weakened", 0.35)

    @pytest.mark.asyncio
    async def test_confirmed_finalist_records_depths_and_stability(self):
        parsed, records = _records_for(F3_EXCERPT)
        initial = await build_explained_candidates(parsed, records, include_hce=False)
        target = next(item for item in initial["candidates"] if item["ply"] == 1)
        ply = parsed["plies"][0]
        before = chess.Board(ply["before_fen"]).fen()
        after = chess.Board(ply["after_fen"]).fen()
        analyses = {
            before: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                    "pv": [chess.Move.from_uci("f2f3")],
                },
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(-100), chess.WHITE),
                    "pv": [chess.Move.from_uci("h2h3")],
                },
            ],
            after: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                    "pv": [chess.Move.from_uci("d6g3")],
                }
            ],
        }
        with patch(
            "chess_lens_mcp.explained_moments._analyse_verified_positions",
            new=AsyncMock(return_value=analyses),
        ) as verify_engine:
            verified = await verify_explained_candidates(
                parsed,
                records,
                [target],
                verification_depth=18,
                include_hce=False,
            )
        assert verify_engine.await_count == 1
        confirmed = next(item for item in verified["candidates"] if item["ply"] == 1)
        assert confirmed["verification_stability"] == 1.0
        assert confirmed["verification_depth"] == 18
        assert confirmed["initial_clip_score"] == target["clip_score"]
        assert confirmed["score_components"]["visible_consequence"] >= 0.4

    @pytest.mark.asyncio
    async def test_disappeared_claim_is_rejected_after_verification(self):
        parsed, records = _records_for(F3_EXCERPT)
        initial = await build_explained_candidates(parsed, records, include_hce=False)
        target = next(item for item in initial["candidates"] if item["ply"] == 1)
        ply = parsed["plies"][0]
        before = chess.Board(ply["before_fen"]).fen()
        after = chess.Board(ply["after_fen"]).fen()
        analyses = {
            before: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(200), chess.WHITE),
                    "pv": [chess.Move.from_uci("g1h1")],
                },
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(100), chess.WHITE),
                    "pv": [chess.Move.from_uci("e1e2")],
                },
            ],
            after: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(-100), chess.WHITE),
                    "pv": [chess.Move.from_uci("d6g3")],
                }
            ],
        }
        with patch(
            "chess_lens_mcp.explained_moments._analyse_verified_positions",
            new=AsyncMock(return_value=analyses),
        ):
            verified = await verify_explained_candidates(
                parsed,
                records,
                [target],
                verification_depth=18,
                include_hce=False,
            )
        rejected = next(item for item in verified["rejected"] if item["ply"] == 1)
        assert rejected["score_components"]["verification_stability"] == 0.0
        assert "verification_unconfirmed" in rejected["rejection_reasons"]
        assert any(
            penalty["code"] == "verification_disappeared"
            for penalty in rejected["penalties"]
        )


class TestMcpExplainedControls:
    @pytest.mark.asyncio
    async def test_omitted_mode_keeps_commentary_output_without_explained_fields(
        self,
    ):
        from fastmcp.client import Client

        pgn = '[Result "*"]\n\n1. e4 d5 2. Nc3 dxe4 3. Nxe4 *'
        parsed, records = _records_for(
            pgn,
            {
                5: {
                    "best_eval": {"score_cp": 200},
                    "played_eval": {"score_cp": 200},
                    "second_eval": {"score_cp": -200},
                }
            },
        )
        with patch(
            "chess_lens_mcp.tools.build_key_move_evidence",
            new=AsyncMock(return_value=(parsed, records)),
        ):
            async with Client(mcp) as client:
                result = await client.call_tool(
                    "identify_key_moves", {"pgn": pgn, "include_hce": False}
                )
        data = _tool_data(result)
        item = next(entry for entry in data if entry["ply"] == 5)
        assert item["type"] == "brilliant_only_move"
        assert "clip_score" not in item
        assert "context" not in item
        assert "theme_family" not in item

    @pytest.mark.asyncio
    async def test_explained_mode_returns_only_explained_evidence(self):
        from fastmcp.client import Client

        parsed, records = _records_for(F3_EXCERPT)
        with patch(
            "chess_lens_mcp.key_moves.build_key_move_evidence",
            new=AsyncMock(return_value=(parsed, records)),
        ):
            async with Client(mcp) as client:
                result = await client.call_tool(
                    "identify_key_moves",
                    {
                        "pgn": F3_EXCERPT,
                        "include_hce": False,
                        "selection_mode": "explained",
                    },
                )
        data = _tool_data(result)
        item = next(entry for entry in data if entry["ply"] == 1)
        assert item["theme_family"] == "prophylaxis"
        assert item["clip_score"] >= CLIP_THRESHOLD
        assert item["context"]["legal_moves"] > 0
        assert item["score_components"]["theme_clarity"] >= 0.4

    @pytest.mark.asyncio
    async def test_explained_verification_returns_depth_and_stability(self):
        from fastmcp.client import Client

        parsed, records = _records_for(F3_EXCERPT)
        ply = parsed["plies"][0]
        before = chess.Board(ply["before_fen"]).fen()
        after = chess.Board(ply["after_fen"]).fen()
        analyses = {
            before: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                    "pv": [chess.Move.from_uci("f2f3")],
                },
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(-100), chess.WHITE),
                    "pv": [chess.Move.from_uci("h2h3")],
                },
            ],
            after: [
                {
                    "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                    "pv": [chess.Move.from_uci("d6g3")],
                }
            ],
        }
        with (
            patch(
                "chess_lens_mcp.key_moves.build_key_move_evidence",
                new=AsyncMock(return_value=(parsed, records)),
            ),
            patch(
                "chess_lens_mcp.explained_moments._analyse_verified_positions",
                new=AsyncMock(return_value=analyses),
            ),
            patch(
                "chess_lens_mcp.tools.select_mcp_verification_subset",
                new=MagicMock(
                    side_effect=lambda candidates, limit=8: [
                        item for item in candidates if item["ply"] == 1
                    ][:limit]
                ),
            ),
        ):
            async with Client(mcp) as client:
                result = await client.call_tool(
                    "identify_key_moves",
                    {
                        "pgn": F3_EXCERPT,
                        "include_hce": False,
                        "selection_mode": "explained",
                        "verification_depth": 18,
                    },
                )
        data = _tool_data(result)
        item = next(entry for entry in data if entry["ply"] == 1)
        assert item["verification_depth"] == 18
        assert item["verification_stability"] == 1.0

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "arguments",
        [
            {"selection_mode": "fancy"},
            {"selection_mode": "explained", "verification_depth": 0},
            {"selection_mode": "explained", "verification_depth": True},
            {"selection_mode": "commentary", "verification_depth": 18},
        ],
    )
    async def test_invalid_explained_controls_fail_without_engine(self, arguments):
        from fastmcp.client import Client
        from fastmcp.exceptions import ToolError

        with patch("chess.engine.popen_uci") as popen:
            async with Client(mcp) as client:
                with pytest.raises(ToolError):
                    await client.call_tool(
                        "identify_key_moves",
                        {"pgn": '[Result "*"]\n\n1. d4 *', **arguments},
                    )
        popen.assert_not_called()


class TestRealStockfishExplainedFixtures:
    @needs_stockfish
    @pytest.mark.asyncio
    async def test_recapture_fixture_is_gated_with_real_engine(self):
        assert STOCKFISH_BIN is not None
        original = _binary_path()
        _set_binary_path(STOCKFISH_BIN)
        try:
            pgn = '[Result "*"]\n\n1. e4 d5 2. Nc3 dxe4 3. Nxe4 *'
            _, _, explained = await build_explained_moment_evidence(
                pgn, depth=8, include_hce=False
            )
        finally:
            _set_binary_path(original)
        assert all(item["ply"] != 5 for item in explained["candidates"])

    @needs_stockfish
    @pytest.mark.asyncio
    async def test_sacrifice_fixture_prefers_initiator_with_real_engine(self):
        assert STOCKFISH_BIN is not None
        original = _binary_path()
        _set_binary_path(STOCKFISH_BIN)
        try:
            _, _, explained = await build_explained_moment_evidence(
                QXF6_EXCERPT, depth=8, include_hce=False
            )
        finally:
            _set_binary_path(original)
        assert any(item["ply"] == 1 for item in explained["candidates"])
        assert all(item["ply"] != 5 for item in explained["candidates"])

    @needs_stockfish
    @pytest.mark.asyncio
    async def test_durable_error_fixture_qualifies_with_real_engine(self):
        assert STOCKFISH_BIN is not None
        original = _binary_path()
        _set_binary_path(STOCKFISH_BIN)
        try:
            _, _, explained = await build_explained_moment_evidence(
                '[Result "0-1"]\n\n1. f3 e5 2. g4 Qh4# 0-1\n',
                depth=8,
                include_hce=False,
            )
        finally:
            _set_binary_path(original)
        assert any(item["ply"] == 3 for item in explained["candidates"])

    @needs_stockfish
    @pytest.mark.asyncio
    async def test_quiet_defence_fixture_qualifies_with_real_engine(self):
        assert STOCKFISH_BIN is not None
        original = _binary_path()
        _set_binary_path(STOCKFISH_BIN)
        try:
            _, _, explained = await build_explained_moment_evidence(
                F3_EXCERPT, depth=12, include_hce=False
            )
        finally:
            _set_binary_path(original)
        item = next(item for item in explained["candidates"] if item["ply"] == 1)
        assert item["theme_family"] in {
            "prophylaxis",
            "king_safety",
            "defence",
            "only_move_defence",
        }

    @needs_stockfish
    @pytest.mark.asyncio
    async def test_transient_error_fixture_is_gated_with_real_engine(self):
        assert STOCKFISH_BIN is not None
        original = _binary_path()
        _set_binary_path(STOCKFISH_BIN)
        try:
            _, _, explained = await build_explained_moment_evidence(
                A5_EXCERPT, depth=10, include_hce=False
            )
        finally:
            _set_binary_path(original)
        assert all(item["ply"] != 1 for item in explained["candidates"])
        rejected = next(item for item in explained["rejected"] if item["ply"] == 1)
        assert "transient_swing" in rejected["rejection_reasons"]


def _binary_path() -> str:
    from chess_lens_mcp import engine

    return engine.sf.path


def _set_binary_path(path: str) -> None:
    from chess_lens_mcp import engine

    engine.sf.path = path
