# MCP Tool Reference

Full input/output contract for the five tools exposed by the `chess-lens-mcp` server. The [README](../README.md#mcp-tools) carries the at-a-glance table; this document carries the details and JSON samples.

The normative form of this contract lives in [`openspec/specs/chess-analysis-tooling/spec.md`](../openspec/specs/chess-analysis-tooling/spec.md). When the two disagree, the spec wins.

## Shared conventions

The server exposes exactly five tools: `analyze_position`, `analyze_move`, `analyze_game`, `identify_key_moves`, and `fen_from_pgn`. Every call takes a single JSON object and returns a JSON object (or array) directly; invalid input raises a clear error and never fabricates evaluation or feature data.

NNUE scores are relative to the side to move before the candidate move. HCE evaluations and feature totals are White-relative net blends tapered with the material phase in `[0, 24]` and rounded to two decimals; zero and null values are omitted. `hce_deltas` always includes `total` and includes any other feature only when its absolute shift exceeds `0.05`. The `hce` and `missed` maps in `analyze_game` follow the same feature-selection and pruning rule.

## `analyze_position`

Accepts either a complete legal FEN, or exactly one legal PGN with a positive `move_number` and `color` (`white` or `black`). The PGN selector addresses a main-line move by its displayed move number and mover color, and analysis uses the position immediately before that move. Do not combine FEN and PGN inputs. `candidate_count` is optional and positive (default `1`) in either form. It returns the analyzed position's blended `baseline_hce` and up to that many legal moves ranked by NNUE search, each with flattened score fields (`score_cp` and optional `mate_in`), a principal variation (`pv`) capped at 6 ply, and `hce_deltas` relative to baseline. The `fen` result field contains the analyzed position's FEN. A terminal position returns an empty `candidates` list.

Sample input:

```json
{
  "fen": "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
  "candidate_count": 2
}
```

Alternatively, select a position directly from the PGN main line:

```json
{
  "pgn": "[Result \"*\"]\n\n1. e4 e5 *",
  "move_number": 1,
  "color": "black",
  "candidate_count": 2
}
```

Sample output:

```json
{
  "fen": "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
  "score_perspective": "side to move",
  "baseline_hce": {
    "total": 0.65,
    "Material": 0.07,
    "Pawns": -0.02,
    "Mobility": 0.41,
    "King_safety": 0.07,
    "Threats": -0.02,
    "Space": 0.13
  },
  "candidates": [
    {
      "move": "e7e5",
      "score_cp": -34,
      "pv": ["e7e5", "g1f3", "b8c6", "b1c3", "g8f6", "f1b5"],
      "hce_deltas": {
        "total": -0.65,
        "King_safety": -0.07,
        "Material": -0.07,
        "Mobility": -0.41,
        "Space": -0.13
      }
    },
    {
      "move": "c7c5",
      "score_cp": -45,
      "pv": ["c7c5", "g1f3", "e7e6", "b1c3", "b8c6", "d2d4"],
      "hce_deltas": {
        "total": -0.14,
        "Mobility": -0.1,
        "Space": -0.1
      }
    }
  ]
}
```

## `analyze_move`

Accepts either a complete legal FEN and one legal UCI move, or exactly one legal PGN with a positive `move_number` and `color` (`white` or `black`). PGN selection addresses a main-line move by its displayed move number and mover color; the tool infers the played move's UCI and analyzes it from the position immediately before that move. Do not combine FEN and PGN inputs or provide `move_uci` with PGN input. It returns the analyzed position's `baseline_hce`, the forced-root NNUE `score_cp` (with optional `mate_in`), the move's truncated `pv`, and `hce_deltas` for the resulting position. Its `fen` result field contains the pre-move FEN, and `move` contains the analyzed move in UCI. Invalid positions, selectors, or moves raise a clear error.

Sample input:

```json
{
  "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
  "move_uci": "e2e4"
}
```

Alternatively, the PGN selector identifies the move to evaluate; no `move_uci` is needed:

```json
{
  "pgn": "[Result \"*\"]\n\n1. e4 e5 *",
  "move_number": 1,
  "color": "black"
}
```

Sample output:

```json
{
  "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
  "move": "e2e4",
  "score_perspective": "side to move before the move",
  "score_cp": 40,
  "pv": ["e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4"],
  "baseline_hce": {
    "total": 0.0
  },
  "hce_deltas": {
    "total": 0.65,
    "King_safety": 0.07,
    "Material": 0.07,
    "Mobility": 0.41,
    "Space": 0.13
  }
}
```

## `analyze_game`

Accepts exactly one legal PGN game and an optional positive integer `depth` (default `12`), and returns a chronological JSON array with one lean object per main-line ply. The tool runs Stockfish itself at the requested depth, computing NNUE and HCE evidence over FEN-deduplicated positions and comparing each played move against the engine's best move for that ply's pre-move position. Each element is delta-only:

- `ply` — the 1-based ply number.
- `move` — the played move in SAN.
- `best` — the engine's best move in UCI, present only when the played move differs from it.
- `cpl` — the mover-relative centipawn loss `best - played`, present only when non-zero. Mate is folded into centipawns with the existing signed convention `sign * (10000 - 100 * |mate_in|)`.
- `hce` — played-result-minus-baseline blended feature shifts; always includes `total`.
- `missed` — played-result-minus-best blended feature shifts, present only when the played move differs from the engine best.

No principal variation or game metadata is returned. Empty, malformed, illegal, or multiple-game PGNs and non-positive `depth` raise a clear input error and no partial evidence is returned.

> **Migration note:** an earlier `analyze_game` returned a single object with `metadata`, `strategic_snapshots`, and `key_moments`. Callers holding that object shape must migrate to the per-ply array.

Sample input:

```json
{
  "pgn": "[Result \"*\"]\n\n1. e4 e5 *",
  "depth": 12
}
```

Sample output:

```json
[
  {
    "ply": 1,
    "move": "e4",
    "hce": { "total": 0.65, "Material": 0.07, "Mobility": 0.41, "Space": 0.13 }
  },
  {
    "ply": 2,
    "move": "e5",
    "best": "g8f6",
    "cpl": 18,
    "hce": { "total": -0.1, "Mobility": -0.08 },
    "missed": { "total": -0.18, "Mobility": -0.14 }
  }
]
```

## `identify_key_moves`

Accepts exactly one legal PGN, optional positive `depth` (default `12`), optional boolean `include_hce` (default `true`), and optional `selection_mode` (`commentary` or `explained`, default `commentary`). Explained mode also accepts optional positive `verification_depth`; supplying it with commentary mode is an error. The tool runs Stockfish itself: it evaluates every main-line ply with NNUE at the requested depth, retains the best, second-best (when available), and played move evaluations and principal variations (capped at six plies), and records legal-move counts plus synthesized terminal evaluations for game-ending moves. Empty, malformed, illegal, or multi-game PGNs and invalid controls raise a clear input error before engine analysis. When `include_hce` is `true`, White-relative blended HCE comparisons use unique canonical positions; when `false`, no HCE evaluation runs and both HCE delta fields are omitted.

### Commentary mode (default)

The existing whole-game selection contract is unchanged. It returns a chronological JSON array of selected plies with `ply`, played SAN `move`, best UCI `analysis_move`, primary `type`, `priority`, and `delta_w`. Available values include `sharpness`, `swing`, `best_eval`, `played_eval`, and mover-perspective `nnue_eval_change_cp`; material-equal moments may carry `tags: ["positional_shift"]`, which marks a played-move evaluation loss and is not evidence of a good positional plan. When HCE is enabled, `hce_deltas` (played minus baseline) and `missed_hce_deltas` (played minus best) are included when available. Delta-W, Sharpness, and Swing use `W(e) = 1 / (1 + 10^(-e / 4.0))` for `e = score_cp / 100`; positive mate scores map to `1.0` and negative mate scores to `0.0`. Delta-W and Sharpness are mover-relative, while Swing is White-relative. Primary types are `major_blunder_turning_point` (`delta_w > 0.25`), `brilliant_only_move` (`delta_w < 0.02` and `sharpness > 0.30`), `missed_opportunity` (`delta_w > 0.12`), and `evaluation_swing` (`swing > 0.20`). Selection is capped at `ceil(15 * ceil(plies / 2) / 40)` moments, reserves qualifying positional-shift candidates across represented phases when possible, and never invents a moment to meet the target.

### Explained-moment mode

`selection_mode: "explained"` returns only qualified short-form-video candidates, ordered by descending `clip_score` then ascending `ply`; no phase-reservation step can displace the best clip. Each item includes `qualified`, `clip_score`, `score_components`, `penalties`, `rejection_reasons` (empty for returned items), `initial_depth`, `verification_depth`, `verification_stability`, `theme_family`, `theme_tags`, `sequence_id`, `initiating_ply`, `role`, `eligible_as_primary`, `context`, and `consequence`.

`context` records `legal_moves`, `capture`, `immediate_recapture`, `en_passant`, `promotion`, `castling`, `capture_square` when applicable, `gives_check`, `gives_mate`, net mover-perspective `material_delta`, `sole_legal_reply`, `game_ending`, `last_ply`, moved piece type/value, and SAN `best_pv`/`played_pv` (each capped at six plies). `consequence` inspects up to six actual following plies and records `available_plies`, `pv_matched_plies`, `concrete_plies`, `mate_ply`, `material_recovered_ply`, `reversal_ply`, `persistent`, `immediate_reversal`, and `assessment`.

The five normalized score components are `outcome_relevance` (0.25), `non_obviousness` (0.25), `theme_clarity` (0.20), `visible_consequence` (0.20), and `verification_stability` (0.10) inside `clip_score = clamp01(weighted sum - penalties)`. Qualification requires `clip_score >= 0.60`, `non_obviousness >= 0.40`, `theme_clarity >= 0.40`, and `visible_consequence >= 0.40`, with no hard gate. Hard rejection reasons include `forced_reply`, `terminal_move_without_consequence`, `trivial_recapture`, `routine_capture`, `no_clear_strategic_theme`, `routine_opening_move`, `transient_swing`, and `automatic_payoff`. Captures and recaptures remain eligible when an independent check, mate, promotion, fork/double attack, sacrifice, defensive purpose, or dominant strategic theme supports them. Quiet best or near-best moves can qualify as strategic candidates through board geometry or a dominant non-material HCE feature even without evaluation loss or `positional_shift`.

Tactical sequences share `sequence_id`; linked later candidates carry the initiating `initiating_ply` and `eligible_as_primary: false`, while routine payoff captures are rejected as `automatic_payoff`. If `verification_depth` is supplied, the MCP tool reanalyzes only a bounded shortlist (the strongest preliminary candidates plus their linked initiators, at most eight) and returns the verified candidates. Disappeared or weakened claims receive reduced `verification_stability`, explicit penalties, and are rejected when unconfirmed. Direct Python callers can reuse existing evidence with `build_explained_moment_evidence` and `verify_explained_moment_evidence` from `chess_lens_mcp.key_moves`.

Sample commentary input:

```json
{
  "pgn": "[Result \"*\"]\n\n1. e4 e5 2. Qh5 Nc6 3. Qxf7+ Kxf7 *",
  "depth": 12,
  "include_hce": true
}
```

Sample explained-mode input:

```json
{
  "pgn": "[Result \"*\"]\n\n1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. O-O Nf6 5. d3 d6 6. f3 *",
  "selection_mode": "explained",
  "verification_depth": 18,
  "include_hce": true
}
```

Sample output:

```json
[
  {
    "ply": 5,
    "move": "Qxf7+",
    "analysis_move": "f1c4",
    "type": "major_blunder_turning_point",
    "priority": 0.8425,
    "delta_w": 0.4212,
    "best_eval": { "score_cp": -34 },
    "played_eval": { "score_cp": -604 },
    "sharpness": 0.0712,
    "swing": 0.4212,
    "nnue_eval_change_cp": 570,
    "hce_deltas": { "total": 0.62, "Material": 0.31, "Queens": 0.17, "Threats": 0.23 },
    "missed_hce_deltas": { "total": -0.55, "Bishops": 0.06, "King_safety": -1.12, "Material": 0.24, "Queens": 0.17, "Threats": 0.21 }
  }
]
```

## `fen_from_pgn`

Accepts exactly one legal PGN game, a positive move number, and a color (`white` or `black`). It returns the board position immediately before that side's move at that move number. Malformed, illegal, multiple-game, or out-of-range selections raise a clear error.

Sample input:

```json
{
  "pgn": "[Event \"Sample\"]\n[Result \"1-0\"]\n\n1. e4 e5 2. Nf3 Nc6 1-0\n",
  "move_number": 1,
  "color": "black"
}
```

Sample output:

```json
{
  "fen": "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
}
```

## Workflows

For a position, pass its FEN to `analyze_position` with `candidate_count=3` to get the baseline and top candidate moves. Or pass a PGN with `move_number` and `color` to either analysis tool; the selector identifies a main-line move and analysis starts from its pre-move position. Use `analyze_move` with FEN plus UCI for a specified legal move, or with PGN selection to infer and evaluate the played move. A terminal position returns no candidate moves.

For a game, pass the legal PGN to `analyze_game` to get the full chronological per-ply timeline, or to `identify_key_moves` to get only the selected commentary-worthy moments; both compute their NNUE and HCE evidence internally. Use `fen_from_pgn` when you need the pre-move FEN itself.
