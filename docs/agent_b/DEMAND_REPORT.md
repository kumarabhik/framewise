# Unmet-demand report (LANE B, N2; combined design §6)

**SYNTHETIC/UNVERIFIED demand signal: not a sales forecast, not shopper prevalence.** Offline, read-only,
validation split only. The test split is never read; a scramble test proves it. Date: 2026-12-20.

Code: `src/framewise/evals/demand_report.py`. Tests: `tests/test_demand_report.py`, 14 pass (18.5 s).

## Protocol (fixed; no per-case choices)

There is no logged filter-session data, so each validation purchase yields up to two request signatures, built
from the purchased frame as a stand-in for "the style the shopper wanted":

- **band**: the shopper's recorded band if the config records one (fixture), else the purchased frame's band
  (Odin is `declared_live`). If both are unknown, the request is incomplete.
- **same_style**: "Only" locks on the purchased frame's shape and colour, using the first two lock keys in fixed
  order, as `lock_coverage` does with k = 2. Locking all four attributes left about 96% of requests underfilled
  (fewer than 10 frames), which carried no signal; `STYLE_LOCKS` is a parameter.
- **same_style_cheaper**: same_style plus a budget of the purchased price − ₹1.
- **unmet** means the popularity ranker, fitted on pre-validation history only, shows fewer than 10 frames.

Each unmet request keeps every flag that applies and gets one primary gap, using the design's conservative precedence:

1. `incomplete_request`: no band.
2. `retrieval_gap`: shown < min(10, eligible).
3. `stock_gap`: always 0, **UNCHECKED**, because stock is unknown in this data.
4. `evidence_gap`: frames that fail only on unknown facts (band, attribute or price) could change the answer:
   none → some, or underfilled → full.
5. `price_gap`: `relax.propose_relaxations` offers raise_budget.
6. `potential_design_gap`: no catalogue frame matches band + locks at any price, and there is no evidence gap.
7. `thin_assortment`: none of the above. Some frames exist and all are shown, but there are fewer than 10 and no
   budget fix. **This is not one of the six classes in the brief.** It is added so that every request gets exactly
   one class without miscalling depth shortfalls as design gaps. The design counts only class 6 as a design gap.

Grouping: (band, locked values, request kind), capped at one request per shopper per group. A group is reported
only with ≥ 5 distinct shoppers. The unmet rate is unmet / comparable requests, with a Wilson 95% interval.
Smaller groups are pooled as "<5". No shopper or frame ids appear in any output; a test checks every id.

## Results (measured)

Commands:
- `python -m framewise.evals.demand_report --out docs/agent_b/demand_fixture`
- `python -m framewise.evals.demand_report --data-dir data/odin --config config/odin.yaml --out artifacts/agent_b/demand_odin`

Output files:
- fixture: `docs/agent_b/demand_fixture.{json,md}`;
- Odin: `artifacts/agent_b/demand_odin.{json,md}`, gitignored. Odin's catalogue is real Lenskart data, so its group
  table (attribute combinations with counts) stays out of Git; only the totals are below.

| dataset | kind | requests | unmet (<10) | 0 results | incomplete | retrieval | stock | evidence | price | design | thin |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fixture 842b5bba | same_style | 1568 | 1197 | 2 | 0 | 0 | 0 UNCHECKED | 0 | 0 | 2 | 1195 |
| fixture | same_style_cheaper | 1568 | 1476 | 467 | 0 | 0 | 0 UNCHECKED | 0 | 1470 | 2 | 4 |
| Odin 035a12e6 | same_style | 1562 | 1272 | 70 | 70 | 0 | 0 UNCHECKED | 124 | 0 | 0 | 1078 |
| Odin | same_style_cheaper | 1562 | 1481 | 914 | 70 | 0 | 0 UNCHECKED | 149 | 1262 | 0 | 0 |

Group counts:
- fixture: 184 groups reported (≥ 5 shoppers, ≥ 1 unmet); 120 groups / 280 requests suppressed (<5);
- Odin: 183 groups reported; 312 groups / 716 requests suppressed (<5).

Each run takes about 4–5 s.

Reading the results:
- **No retrieval gaps.** Whenever eligible frames exist, the ranker shows min(10, eligible).
- **Underfills mostly come from catalogue depth.** Size + shape + colour across 757 frames often leaves fewer than
  10, so most same_style shortfalls are `thin_assortment`.
- **Odin's evidence gaps are real catalogue facts.** 55 frames have an unknown size and 20 an unknown colour, and
  they could change 124 + 149 answers. Under the design's precedence that routes them to catalogue operations
  before any pricing or design conclusion.
- **Incomplete requests on Odin:** the 70 are purchases of frames with an unknown size under declared_live.
- **Potential design gaps:** 2 on the fixture, 0 on Odin.

## Limits

- The requests are a protocol, not observed searches. The purchased frame is a stand-in for intent, and the
  budget rule is arbitrary (price − ₹1). The numbers describe the catalogue's depth around past purchases, not
  shopper demand.
- Stock is unknown, so stock gaps are UNCHECKED.
- The k = 5 threshold is the brief's default; the design proposes ≥ 30 distinct authorised shoppers over 28 days
  for market analysis.
- Nothing here is a sales projection.
