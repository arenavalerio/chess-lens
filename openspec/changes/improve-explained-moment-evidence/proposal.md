# Proposal

## Why

The current key-move engine finds evaluation turning points, but its evidence does not distinguish an instructive social-video moment from an obvious recapture, automatic payoff capture, forced reply, or temporary evaluation swing. Its `positional_shift` tag also identifies played-move evaluation losses rather than good positional decisions, so downstream selection cannot reliably optimize for non-obvious moments with one concise strategic or tactical lesson.

## What Changes

- Enrich per-ply key-move evidence with absolute evaluations, legal-choice counts, principal variations, move/capture context, terminal context, and following-game context that is already available or computed during analysis.
- Add explained-moment-specific evidence for routine recaptures and captures, forced replies, tactical initiating moves, consequence durability, competitive relevance, and engine stability without redefining the existing general commentary triggers.
- Add a reusable explained-moment scoring and selection path that favors non-obvious moves with one supportable theme and a visible consequence, while preserving the five-tool MCP surface and existing default `identify_key_moves` behavior.
- Replace the use of `positional_shift` as a proxy for good positional play with strategic-moment evidence based on best/near-best decisions, HCE changes, and board context.
- Preserve the highest-priority explained candidates before whole-game diversity truncation and expose enough ranked candidate evidence for downstream reviewers.
- Add unit and real-engine regression coverage for obvious recaptures, hanging-piece collection, initiating sacrifices, surprising captures with a second point, durable and immediately reversed errors, and quiet prophylaxis.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `chess-analysis-tooling`: Key-move analysis SHALL provide additional explained-moment evidence and an opt-in explained-moment selection path while retaining existing general commentary classifications and defaults.

## Impact

- `chess-lens-mcp/src/chess_lens_mcp/key_moves.py`, parsing/evidence helpers, and `tools.py`.
- The `identify_key_moves` input/output schema will gain backward-compatible optional controls and evidence fields; the MCP server will still expose exactly five tools.
- Unit tests and Stockfish-backed integration tests in `chess-lens-mcp/tests`.
- The repository-root daily selection workflow will consume this evidence through its coordinated `improve-explained-moments-selection` change.
- NNUE/HCE evaluation semantics, existing default commentary output, Stockfish versioning, and the other four MCP tools remain unchanged.
