# Tasks

## 1. Preserve richer raw evidence

- [x] 1.1 Extend per-position analysis records with legal-move counts, capped best/second/played PVs, and existing absolute evaluations while keeping current callers compatible; verify focused `key_moves` unit tests prove the new fields and unchanged existing records.
- [x] 1.2 Add board-derived capture, immediate-recapture, check, material, sole-legal-reply, terminal, and last-ply context helpers; verify synthetic-PGN unit tests cover White/Black moves, en passant, castling, promotion, and terminal moves.
- [x] 1.3 Add public Python entry points for explained candidate generation and finalist verification that reuse parsed boards/records; verify unit tests confirm callers do not rerun initial whole-game analysis and the five-tool MCP inventory remains unchanged.

## 2. Implement triviality and tactical attribution

- [x] 2.1 Implement conservative routine-capture/recapture detection and independent-motif metadata; verify unit tests reject an obvious `Nxf3`-style recapture while retaining a counterintuitive capture with a supported second point.
- [x] 2.2 Implement exact-PV tactical-sequence grouping and earliest non-trivial initiating-ply attribution; verify a `Qxf6`-style initiating sacrifice is preferred over its later `Nxd7`-style collection and unrelated tactics receive distinct sequence IDs.
- [x] 2.3 Add explained-mode hard gates and inspectable rejection reasons for routine replies and automatic payoffs; verify tests show default commentary candidates remain unchanged while explained candidates obey the new gates.

## 3. Implement consequence, strategy, and clip scoring

- [x] 3.1 Compute six-ply actual-line/PV consequence evidence, visible payoffs, persistence, and reversal plies from existing records; verify tests distinguish a durable `a4`-style forced concession from an immediately reversed `a5`-style swing.
- [x] 3.2 Add best/near-best quiet strategic candidate discovery using board geometry and batched dominant-HCE evidence; verify a concrete `f3`-style prophylactic move can qualify without evaluation loss and a generic equal-material mistake cannot qualify as a plan.
- [x] 3.3 Implement normalized clip-score components, penalties, qualification thresholds, theme tags, and score-then-ply ordering without phase reservation; verify deterministic unit tests cover thresholds, ties, incomplete evidence, and highest-priority retention.

## 4. Add targeted verification

- [x] 4.1 Implement bounded before/after and associated-continuation reanalysis at `verification_depth` with canonical-FEN deduplication; verify mocked-engine tests cover shortlist composition, board counts, and no unrelated whole-game reanalysis.
- [x] 4.2 Recompute candidate claims and verification stability after deeper analysis; verify tests confirm a disappeared tactic is penalized or rejected and a confirmed tactic retains its score components and recorded depths.
- [x] 4.3 Add Stockfish-backed positive/negative regression fixtures for routine recapture, initiating sacrifice, durable/transient errors, and quiet defence; verify the focused real-engine tests pass with the pinned binary and remain guarded when Stockfish is unavailable.

## 5. Expose and document explained mode

- [x] 5.1 Extend `identify_key_moves` with backward-compatible `selection_mode` and `verification_depth` controls, explained-only output fields, and input validation; verify MCP tests prove omitted controls reproduce commentary output and invalid controls fail before engine startup.
- [x] 5.2 Update `docs/tools.md`, `README.md`, and the relevant commentary-skill evidence guidance for the new mode and fields; verify documentation examples match the schema and repository markdown checks pass.
- [ ] 5.3 Run `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run pyscn check .`, and `uv run pytest --cov=src` from `chess-lens-mcp`; verify all pass with coverage at least 80%, then rebuild `chess-lens-mcp` and confirm the MCP tool list still contains exactly five tools.

## 6. Coordinated integration check

- [x] 6.1 Run the repository-root selection regression in report-only mode against the rebuilt image; verify the root change's required recent-game examples receive the expected evidence and no default commentary regression is observed.
