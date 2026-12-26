# Design

## Context

See `proposal.md` — Why. `build_key_move_evidence` currently analyzes every pre-/post-move board with MultiPV 2 but retains only each best root move and evaluations. It discards legal-move counts and PVs, while `_build_key_move_candidate` supplies evaluation triggers without move context. `identify_key_moves` then applies a whole-game budget and positional-phase reservations before attaching HCE.

The repository-root ranking script imports this Python code directly, while the commentary agent uses the MCP tool. Both need the same explained-moment semantics, but existing highlights and whole-game commentary depend on the current defaults. The MCP server must continue exposing exactly five tools.

## Goals / Non-Goals

**Goals:**

- Reuse one explained-candidate implementation for direct Python callers and `identify_key_moves`.
- Make triviality, tactical attribution, consequence durability, strategic themes, and verification stability inspectable as structured evidence.
- Preserve default commentary behavior and avoid additional whole-game searches for finalist verification.
- Keep hard filters conservative and expose reasons for every automatic rejection or penalty.

**Non-Goals:**

- No new MCP tool, external opening-book service, neural brilliance model, renderer change, or claim that engine labels equal human entertainment value.
- No change to existing `commentary` trigger thresholds, phase budget, chronological order, or default output.
- No fully automatic natural-language pitch generation; concise prose remains the selection/commentary agent's responsibility.

## Decisions

### 1. Add an opt-in selection mode to the existing tool

Extend `identify_key_moves` with `selection_mode="commentary" | "explained"` and optional `verification_depth`. The default path continues calling the existing candidate builder and selector unchanged.

For Python consumers, expose a public helper that returns parsed plies, raw records, and explained candidates, plus a finalist-verification helper accepting the existing evidence. This avoids the root script importing more private functions or rerunning unchanged positions.

Alternative: change the general definitions of brilliance and positional shifts. Rejected because it would alter highlights and whole-game commentary for a product-specific need.

### 2. Retain computed search and move context in raw records

During the existing per-position search, retain:

- legal-move count;
- best, second, and played PVs capped at six UCI plies;
- best, second, and played evaluations;
- before/after board references by ply index rather than duplicated mutable boards.

Derive move context with `python-chess`: capture, immediate recapture on the preceding capture square, check, material delta, sole legal reply, board-terminal and last-main-line-ply flags. Add SAN PV formatting only at serialization boundaries.

No opening-book network lookup is introduced. Book/theory rejection remains an agent selection rule unless a reliable local source is added later.

### 3. Build a broader explained candidate pool before scoring

Include candidates from the existing evaluation triggers, their related tactical initiating plies, and quiet strategic candidates. A strategic candidate must initially be best/near-best (`delta_w <= 0.03`), non-routine, and have either a board-geometry theme or a dominant HCE change.

For explained mode, batch baseline/played/best HCE for this pool before final scoring. Reuse canonical-FEN deduplication from the existing HCE batch paths. With `include_hce=false`, omit HCE fields and do not create candidates that depend solely on HCE evidence.

The initial dominance test for an HCE theme is a non-total absolute shift of at least 0.12 pawns representing at least half the total absolute non-total feature movement. These constants live in the scoring module and are calibrated with regression fixtures, not spread across callers.

### 4. Use conservative routine-move and tactical-sequence detection

An immediate recapture is deterministic from two consecutive captures on the same square. Routine material collection requires a material-gaining capture without an independent check, sacrifice, mating idea, double attack, defensive purpose, or strategic theme. Ambiguous cases receive metadata and a penalty rather than a hard exclusion.

Link a later payoff to an earlier initiating ply only when the earlier best/played PV matches the actual UCI sequence through that payoff within six plies. Assign the earliest supporting non-trivial ply as the sequence root. This catches a sacrifice whose actual PV ends in automatic collection without relying only on ply distance.

Alternatives such as treating every capture as trivial or clustering solely by proximity were rejected because they would exclude counterintuitive captures and unrelated nearby tactics.

### 5. Assess consequences from the actual line and PV agreement

For each candidate, inspect at most six following main-line plies and their existing evaluations. Record:

- the available continuation plies;
- whether the actual moves match a useful prefix of the best/played PV;
- captures, checks, mate, material recovery, or structural changes that visibly resolve the idea;
- whether an outcome-relevant gain is returned, including the reversal ply;
- whether the claimed refutation or advantage persists for at least two subsequent plies.

A tactic/error has strong consequence evidence when the actual line demonstrates its PV or a visible payoff. A quiet strategic move can instead use an immediate, dominant structural/defensive purpose. An immediately reversed evaluation swing receives a transience penalty and cannot qualify without an independently demonstrated lesson.

### 6. Calculate a bounded, inspectable clip score

Normalize all components to `[0, 1]` and use this initial formula:

```text
clip_score = clamp01(
    0.25 * outcome_relevance
  + 0.25 * non_obviousness
  + 0.20 * theme_clarity
  + 0.20 * visible_consequence
  + 0.10 * verification_stability
  - explicit_penalties
)
```

`verification_stability` is 0.5 when no verification was requested, 1.0 when the claim is confirmed, and 0.0 when it disappears. Initial qualification requires `clip_score >= 0.60`, non-obviousness and theme clarity of at least 0.4, and consequence evidence of at least 0.4, after hard triviality gates.

Return all components, penalty codes, theme tags, sequence ID/root, depths, and rejection reasons. Explained output is sorted by score then ply; no positional-phase reservation can displace the best candidate.

### 7. Verify only shortlisted positions at greater depth

When `verification_depth` is supplied, select the top preliminary candidates plus every linked tactical initiator and the best strategic candidate per game. Reanalyze only their before/after boards and the deduplicated following boards needed for consequence assessment, using MultiPV 2 at the verification depth.

Recompute the affected metrics and stability rather than copying shallow claims. The root workflow chooses its own candidate/game limits; the MCP path uses a small bounded shortlist to control response time.

### 8. Preserve compatibility through explicit tests

Existing commentary tests must remain unchanged and pass without explained-only fields. New tests cover mode validation, record context, hard gates, tactical attribution, strategic discovery, score ordering, consequence reversal, and targeted engine-call counts.

Add Stockfish-backed fixtures for the recent failure/positive patterns, while using synthetic PGNs for deterministic unit tests. Real-engine tests remain guarded by the existing Stockfish marker.

## Risks / Trade-offs

- **Routine-capture heuristics reject a brilliant capture** → Hard-exclude only high-confidence cases; retain counterexamples and expose all reasons for agent review.
- **PV matching misses transpositions or credits the wrong initiator** → Require exact actual-sequence agreement, keep the sequence root inspectable, and allow the selection agent to reject an incorrect grouping.
- **HCE produces plausible but shallow strategic labels** → Require best/near-best play, a dominant theme, and verification; never infer a theme from evaluation loss alone.
- **Verification becomes expensive in long games** → Cap candidate roots, deduplicate FENs, and analyze only associated continuation boards.
- **Depth changes still alter scores** → Record both depths and stability, calibrate on recent games, and avoid presenting scores as absolute truth.

## Migration Plan

1. Implement raw-record retention and explained helpers without changing default MCP output; run the full chess-lens quality gate.
2. Add opt-in MCP controls and regression tests, then rebuild the `chess-lens-mcp` Docker image.
3. Let the coordinated root selection change consume the Python helpers in report-only mode and compare December 20–24 outputs.
4. Enable explained mode in commentary only after the corresponding publisher skill and validation changes are ready.
5. Roll back callers to `commentary` mode and the previous root script if calibration regresses; no data migration is required.
