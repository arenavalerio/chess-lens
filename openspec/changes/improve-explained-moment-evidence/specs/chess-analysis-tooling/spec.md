# Spec Delta

## MODIFIED Requirements

### Requirement: Compute key-move evidence and identify commentary-worthy plies from a PGN
`identify_key_moves` SHALL accept one legal PGN, optional positive `depth` (default 12), `include_hce` (default true), and `selection_mode` (`commentary` or `explained`, default `commentary`). Explained mode SHALL accept optional positive `verification_depth`. The tool SHALL compute per-ply best, second-best, and played NNUE evidence internally, attach HCE to selected plies when enabled, verify only shortlisted explained positions when requested, and return an ordered candidate array.

#### Scenario: Select moments from a PGN by computing evidence internally
- **WHEN** the tool receives one legal PGN
- **THEN** it SHALL run NNUE and, when enabled, HCE itself and return a JSON array containing only qualifying selected plies

#### Scenario: Use the default search depth
- **WHEN** the tool is called without a `depth`
- **THEN** every NNUE analysis SHALL use depth `12`

#### Scenario: Use a caller-supplied search depth
- **WHEN** the tool is called with a positive integer `depth`
- **THEN** every initial NNUE analysis SHALL use that depth

#### Scenario: Default selection remains commentary-compatible
- **WHEN** `selection_mode` is omitted
- **THEN** the tool SHALL use the existing commentary triggers, budget, phase balancing, chronological ordering, and output fields without explained-only fields

#### Scenario: Verify only explained finalists more deeply
- **WHEN** `selection_mode` is `explained` and a positive `verification_depth` is supplied
- **THEN** the tool SHALL reanalyze only shortlisted candidate positions at that depth and include stability evidence from the initial and verification searches

#### Scenario: Reject invalid explained controls
- **WHEN** `selection_mode` is outside the supported values or `verification_depth` is not a positive integer
- **THEN** the tool SHALL return a clear input error and SHALL NOT run an analysis

#### Scenario: Skip HCE when disabled
- **WHEN** `include_hce` is `false`
- **THEN** it SHALL perform no HCE evaluation and SHALL NOT return selected moment HCE comparison fields

#### Scenario: Handle a position with a single legal move
- **WHEN** a ply's pre-move position has exactly one legal move
- **THEN** the second-best evaluation SHALL be unavailable and Sharpness SHALL not qualify for that ply

#### Scenario: Handle a game-ending move
- **WHEN** the played move ends the game
- **THEN** the played-move evaluation SHALL reflect the terminal result and SHALL NOT be fabricated or omitted

#### Scenario: Reject invalid controls
- **WHEN** `depth` is not a positive integer or `include_hce` is not a boolean
- **THEN** the tool SHALL return a clear input error and SHALL NOT run an analysis

#### Scenario: Reject invalid PGN
- **WHEN** the PGN is empty, malformed, illegal, or contains more than one game
- **THEN** the tool SHALL report an error and SHALL NOT return selected moments

## ADDED Requirements

### Requirement: Provide explained-moment move and continuation context
In `explained` mode each candidate SHALL include legal-move count, best and played PVs capped at six plies, capture/recapture/check/terminal context, material change, available following main-line plies, and an assessment of whether those plies demonstrate or reverse the claimed consequence. Unavailable context SHALL be omitted rather than fabricated.

#### Scenario: Immediate recapture is identifiable
- **WHEN** the played move captures on the square of the immediately preceding capture
- **THEN** the candidate identifies it as an immediate recapture independently of its engine classification

#### Scenario: Automatic and surprising captures remain distinguishable
- **WHEN** a capture is evaluated for explained selection
- **THEN** its context records any independent tactical or strategic motif so capture status alone does not determine eligibility

#### Scenario: Following line reverses an advantage
- **WHEN** the outcome-relevant gain is returned within the next six main-line plies
- **THEN** the consequence assessment records the reversal and the affected plies

### Requirement: Gate trivial explained-moment candidates
In `explained` mode the tool SHALL exclude a candidate whose only established lesson is an obvious immediate recapture, collection of an already-hanging piece, sole legal reply, or terminal action without a consequence. A capture with a separately supported tactic, defence, sacrifice, or strategic point SHALL remain eligible.

#### Scenario: Obvious recapture is excluded
- **WHEN** a high-sharpness candidate merely recaptures the piece just captured and has no independent motif
- **THEN** it is not returned in explained mode even when it qualifies as `brilliant_only_move` in commentary mode

#### Scenario: Payoff capture is excluded in favor of its initiator
- **WHEN** a candidate merely collects material made available by an earlier non-trivial tactical decision in the same demonstrated sequence
- **THEN** the payoff candidate is excluded and the initiating ply is retained as a candidate when it independently qualifies

#### Scenario: Surprising capture with a second point is retained
- **WHEN** a capture has a supported defensive, tactical, or strategic purpose beyond winning the captured material
- **THEN** capture or recapture status does not by itself exclude it

### Requirement: Score explained-moment social suitability
In `explained` mode each returned candidate SHALL include a deterministic `clip_score` with component evidence for outcome relevance, non-obviousness, single-theme clarity, visible consequence, and verification stability, plus any applied penalties and supported theme tags. Candidates SHALL be ordered by descending score then ascending ply, without whole-game positional-phase reservation.

#### Scenario: Highest-quality candidate cannot be displaced by phase balancing
- **WHEN** a lower-scoring positional candidate belongs to an unrepresented game phase
- **THEN** it SHALL NOT displace the highest-scoring explained candidate

#### Scenario: Ties are deterministic
- **WHEN** candidates have equal clip scores and penalties
- **THEN** the earlier main-line ply appears first

#### Scenario: Verification changes candidate confidence
- **WHEN** a tactic or evaluation advantage disappears at `verification_depth`
- **THEN** the candidate receives reduced stability evidence and a corresponding penalty rather than retaining unverified confidence

### Requirement: Discover genuine strategic explained moments
In `explained` mode the tool SHALL consider best or near-best non-routine quiet moves with a dominant supported HCE or board-structure theme as strategic candidates. Their eligibility SHALL NOT require played-move evaluation loss or the existing `positional_shift` tag.

#### Scenario: Quiet prophylactic move qualifies
- **WHEN** a non-routine best or near-best quiet move has one supported defensive or structural purpose and passes verification
- **THEN** it may qualify without a large evaluation swing or material change

#### Scenario: Generic evaluation loss is not a strategic plan
- **WHEN** a played move is worse than best but has no dominant supported strategic theme and no demonstrated consequence
- **THEN** it SHALL NOT qualify merely because material is equal and `delta_w` exceeds the positional-shift threshold

### Requirement: Explain tactical sequence attribution
In `explained` mode the tool SHALL associate related candidate plies with a demonstrated tactical sequence and identify the earliest non-trivial initiating ply supported by the game line and engine PV. Candidates from one sequence SHALL carry the same sequence identifier so downstream selection can avoid treating them as independent moments.

#### Scenario: Sacrifice and later collection share a sequence
- **WHEN** an initiating sacrifice leads through demonstrated plies to a later routine material-collection move
- **THEN** both candidates carry the initiating ply and a shared sequence identifier, with only the initiating decision eligible as the primary tactical lesson

#### Scenario: Separate tactics remain independent
- **WHEN** two candidates have distinct tactical geometry and non-overlapping demonstrated consequences
- **THEN** they receive distinct sequence identifiers
