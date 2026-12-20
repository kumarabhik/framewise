# Relaxation offers and size-picker scale: independent checks (LANE B, N1 and N3)

Date: 2026-12-20. Owner decisions: none needed. N3 found a layout defect at phone widths; LANE A fixed it and N3
now passes. N2 (13-relax e2e) passes. Full e2e on :8000: 24 passed, 2 skipped (2.4 min).

## N1: brute-force oracle for `framewise.relax.propose_relaxations`

`src/framewise/evals/relax_oracle.py` shares no code with `relax.py`, only `schemas` and the independent
verifier (`verify.rank.passes`, `verify_top10`). For seeded random SYNTHETIC fixture sessions it builds the session
through a real Framewise app with guarded, confirmed `update_preferences`. It then applies every offer's ops on a fresh
copy of that session, again through the guard, and re-verifies. Each session uses a new guest id, because a confirmed
budget persists across one owner's sessions for a shopper.

Checks (codes as in the report): A one change only; B ops pass the guard, recommend_frames returns ≥1 frame,
eligible_after = true count, shown = min(10, true), verify_top10 passes; C a budget offer is the exact minimum (one
rupee less adds nothing) with the right delta; D no size_band/clear_size_band op, band unchanged, every prior
exclusion still present, no excluded value offered; E a single allowed change helps → at least one offer (false
"no fix"); F no offers when eligible_now ≥ 10; G eligible_now and example_ids correct; H also_allow picks the value
restoring the most frames; I blocked_by equals the oracle's own counts ('budget' / 'only:<attr>').

### Result (relax.py sha256 prefix 14203d442356fd1c, fixture dataset)

Command: `python -m framewise.evals.relax_oracle` (seed 20261220, 200 tight + 40 loose).
Report: `artifacts/agent_b/relax_oracle_20261220T052859Z.{json,md}` (gitignored).

| measure | value |
|---|---|
| sessions | 240: 100 with 0 results, 100 with 1–9, 40 with ≥ 10 |
| offers checked end to end | 356 |
| violations | **0** (all checks A–I) |
| false "no fix" rate | **0 / 182** sessions where some single change restores results |
| missed fix kinds | none (every attribute and budget that can help got an offer) |
| blocked_by = oracle | 100% of sessions |
| propose_relaxations latency | p50 4.4 ms, p95 8.7 ms (fixture, 757 frames, one laptop) |
| oracle wall time | 72 s, nearly all of it applying offers through real sessions |

An earlier informational comparison of blocked_by gave 74%. That was a definition mismatch on my side: I had
tallied the verifier's raw reasons, including exclusions, and counted lock and allow separately. relax.py documents
"frames that pass every constraint except exactly c" over relaxable keys. I rebuilt the oracle count to that
definition independently and made it a hard check (I). It agrees in 240/240.

### Mutation tests (the oracle must flag each)

`tests/test_relax_oracle.py` (18 tests, all pass, 74 s):

- Against the **real** relax.py (monkeypatched wrapper, 30 sessions each), each mutation is flagged:
  - (i) an offer that relaxes an exclusion (prepends `clear` on the excluded attribute) → D_NO_FORBIDDEN;
  - (ii) a budget ₹1 too high → C_BUDGET_MIN;
  - (iii) a two-field offer (also_allow plus a budget raise) → A_ONE_CHANGE.
- Against a test-only brute-force reference proposer (validates the oracle independently of relax.py):
  - the clean reference gives 0 violations over 36 sessions;
  - (i)–(iii) are flagged, and so are: no offers → E_COMPLETE; a size_band op → D_NO_FORBIDDEN; a wrong blocked_by
    listing an exclusion → I_BLOCKED_BY; offers with ≥ 10 results → F_NO_OFFERS.
- The real relax.py passes the oracle (48 sessions, 0 violations, 0 false "no fix").
- `Framewise.suggest_relaxations` returns exactly propose_relaxations' output, leaves the session revision
  unchanged (read-only) and refuses another owner (BLOCK).
- No official path (app, api, guard, popularity, verify) imports the oracle.

Limits: fixture only (no unknown attribute values or prices in it, so the unknown-value rule is exercised only by
the verifier's own tests). The budget is set from in-band price quantiles; single-change completeness covers only
the two offer kinds the design allows.

## N3: size-picker scale preservation (relative mode), `web/e2e/specs/14-scale.spec.js`

For each band with a catalogue width (/api/meta band_sizes), the test measures the rendered width of the frame front
(lens, bridge and end-piece paths; temples and the reference face excluded) in the size picker. It asserts px/mm is
equal across bands within 2%, wider-in-mm is never drawn narrower, and the accessible name states the same mm. The
same checker must fail on broken input: equal widths (and the "147 mm drawn as 131 mm" case) → flagged; one drawing
shrunk 10% in the live DOM → exactly that band flagged.

| width | extra_narrow 127 | narrow 132 | medium 136 | wide 140 | extra_wide 145 | result |
|---|---|---|---|---|---|---|
| 1440 px | 100.7 px | 104.7 | 107.8 | 111.0 | 114.9 | **PASS** (all within 0.1%) |
| 400 px | 105.1 px | 109.2 | 112.5 | 115.8 | **138.1** | **FAIL**: extra_wide 15.1% over scale |

Cause (read from `web/src/styles.css`, not changed): below 641 px the picker is a 2-column grid and the odd 5th card
spans both columns (`.band:last-child:nth-child(odd) { grid-column: 1 / -1 }`). Its drawing is
`width: 100%; max-width: 160px`, so it renders bigger than the four half-width cards. A shopper on a phone sees
extra_wide about 15% wider than it really is relative to the others. The broken-comparison checks pass at both widths.
The fix is LANE A's: give every band's drawing the same rendered width at a breakpoint, for example a fixed
px width. Then rerun this spec.

### N3 rerun after LANE A's fix (fixed SVG width per breakpoint)

`npx playwright test specs/14-scale.spec.js` against :8000: **2/2 passed** (1440 px and 400 px). The broken
comparisons still fail as required.

## N2: `web/e2e/specs/13-relax.spec.js` (1440 px and 400 px): 2/2 passed

Steps: guest → Medium → Hide black → Only clubmaster → budget slider at its minimum (₹100) → Apply. Then:
- /relaxations reports 0 eligible, and 0 cards show;
- the "Smallest change to see more" section lists exactly the API's offers. None has a size op, none offers the
  hidden value, no label mentions size or black, and no Hide/Show chip appears;
- tapping an offer (the budget one when present) gives min(10, eligible_after) cards;
- the Active filters show the new budget chip, and "No black" and "Only clubmaster" are still there.

Observed on Odin (both widths): blocked_by {budget: 2, only:shape: 0}; one offer, "Raise budget to ₹800 (+₹700)";
after applying it, 1 card and the chip "Up to ₹800". Why 2 then 1: two frames are held back only by the budget; ₹800 is
the cheaper of the two, so it restores one. A higher raise would restore both, but would not be the minimum.

Limit: in this reproducible state the only offer is a budget raise. A ₹100 budget blocks every other shape too, so
no also_allow offer appears. The "never offer a hidden value" rule is therefore asserted in the UI but not
stressed here. The N1 oracle covers it across 356 offers, including also_allow offers on attributes with exclusions.
