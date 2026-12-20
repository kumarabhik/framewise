# Decisions

## 2026-12-19 12:21 IST — Bedrock provider plumbing added before Iteration 0 baseline

- **Proposed change:** Add `framewise bedrock models|check|plan` CLI commands, `src/framewise/planner.py` (one bounded Converse call, forced `submit_plan` tool schema, max 512 output tokens, timeout from config, zero retries) and typed provider config with env overrides.
- **Evidence:** Owner request ("I have AWS credits for Bedrock, include it in my CLI"). 40 offline pytest cases pass using a fake client. No live call made yet: this machine has no AWS credentials configured (`NoCredentialsError`).
- **Consequence:** Deviates from agents.md §2 order (eval + Iteration 0 baseline first; Bedrock is Iteration 1). Kept isolated: no ranking, guard or write path touches the planner, and the baseline needs neither boto3 nor network. `provider.enabled` stays `false` in fixture.yaml; enable per shell with `FRAMEWISE_BEDROCK_ENABLED=1`.
- **Safety:** Input screen blocks Rx terms, signed lens powers, PD, emails and phone numbers before any call. Output is Pydantic-validated (extra fields forbidden, four lock attributes only). Budget accepted only if the number appears in the shopper text. AWS credits do not make cost zero: cost is `UNMEASURED` until token rates and their source are set in config. Official cost cap still UNVERIFIED.
- **Acceptance:** `python -m framewise bedrock check` returns `status: OK` with real token counts; `bedrock plan "gold nahi, 2500 tak"` returns `check.decision: ACCEPT`. Not yet met (no credentials).
- **Not done:** deterministic Hinglish fallback parser, trace persistence, controller wiring, catalogue vocab injection.
- **Owner:** Abhishek Kumar.

## 2026-12-19 19:20 IST — Post-hackathon: hybrid AI search (typed filters + local semantic ranking)

- **Proposed change:** New skill `ai_search` (`src/framewise/search.py`, flag `ENABLE_AI_SEARCH`, UI box at Step 3). Free text goes through the existing `interpret_text` (Bedrock only if enabled, query text only; else deterministic parser). Its ops become hard filters **for that search only** and only when its decision is ACCEPT. Merge is strict: session band, exclusions unioned, budget = min(saved, query), a conflict with a saved lock/exclusion → ASK. Vague style text (no ops, only MODEL_ASKED/UNSUPPORTED_PROPERTY, no negation words) → semantic ordering only, labelled. Ranking over all eligible frames by local similarity (all-MiniLM-L6-v2 from the local HF cache, offline; TF-IDF fallback, disclosed), tie-break popularity. `verify_top10` on merged restrictions; snapshot `ai_search:<backend>` so try-on uses the unchanged guard.
- **Evidence:** `python -m framewise search-eval --backend {tfidf,minilm}` (synthetic, provider disabled, band medium, author-written labels). P@10, fixed denominator 10:
  - dev explicit (n=20, ceiling 0.73): exact-filter 0.64, semantic-only 0.425/0.465, hybrid 0.68 (tfidf) / 0.715 (minilm)
  - dev vague (n=10): exact 0.21, semantic 0.87/0.93, hybrid 0.86/0.93
  - **held-out** explicit (n=5, ceiling 0.56): exact 0.56, semantic 0.28/0.26, hybrid 0.56 — 0 label violations for exact and hybrid
  - **held-out** vague (n=5): exact 0.34, semantic 0.72/0.68, hybrid 0.72/0.66
  - latency: hybrid warm p50 45 ms (tfidf) / 59 ms (minilm) local CPU; backend cold load 2.0 s / 13 s (first search only)
- **Interpretation:** on held-out queries the semantic part adds nothing for explicit queries (hybrid = exact) and roughly doubles P@10 for vague ones; semantic-only is unsafe for explicit/negated queries (36–37 violating frames out of 50). MiniLM is **not** shown to beat TF-IDF on held-out (n=5); it stays the default because the owner asked for local embeddings, and TF-IDF is the automatic fallback. Vague labels overlap the hand-written glossary (circular risk). Not significant; synthetic only; no real-world uplift claimed.
- **Changes made after seeing dev results** (so the dev rows are not untouched): generic-word stopwords in the semantic query; "full frame" removed from the glossary; glossary physical claims (lightweight, flexible, durable, kids) removed because the catalogue has no such data. Held-out queries were written before the stopword change and were run once after it, then twice more after correctness-only changes (negation word list shared with the parser; numbers and budget words removed from the semantic query, so a filter-only query like "gold nahi, 2500 tak" is ordered by popularity instead of a meaningless similarity); numbers did not move.
- **Bug found and fixed (commit 298dae6):** the deterministic parser ACCEPTed "oval frames, nothing red" as *lock colour=red* and "metal round glasses no gold" as *exclude metal, round, gold*. Negation now has a scope (prefix cues → values after; nahi/mat → values before; `bina` on both sides → ASK). This also affected the Step 2 text box, where the shopper sees and confirms ops before anything is saved.
- **Acceptance:** 259 pytest pass (29 search, 2 AppTest UI, 13 negation); release gate validation 24/24 cases + 24/24 journeys, 0 blockers; tests show no frame IDs or shopper IDs in the provider payload, other owner → BLOCK with no snapshot, injection/contradiction → ASK with no snapshot, search never writes preferences.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-19 19:45 IST — Post-hackathon: owner-scoped "forget my data"

- **Change:** `propose_forget` / `confirm_forget` skills (`src/framewise/privacy.py`), checks in the independent guard (`forget_propose_check`, `forget_confirm_check` in `guard.py`), sidebar UI "Privacy · forget my data".
- **Policy:** scope is derived by the guard from ownership columns, never from a UI-supplied list. Propose changes nothing and lists exact counts. Confirm needs owner match, an untampered digest, an unexpired request, a valid idempotency key, and an unchanged scope (`STALE_SCOPE` if anything was added after the shopper saw the summary). Then, in one `BEGIN IMMEDIATE` transaction: delete all domain rows (shopper, Rx revisions, sessions, preferences, snapshots, swap assessments, proposals, pending sandbox requests, reviews, A/B assignment/events); pseudonymise `guard_decision` (owner → per-DB salted hash, session link removed); replace the actor and session IDs in `trace_step` with `[forgotten]`. Same key replays; another key after completion → `PROPOSAL_ALREADY_CONSUMED`; every decision (incl. denials) is recorded.
- **Not covered, disclosed in the summary:** the read-only source dataset (synthetic files) is not modified; a new session for the same ID re-reads it. Saved artifacts outside the DB (eval reports) are not scanned; they hold no per-shopper rows in this repo.
- **Evidence:** `tests/test_privacy.py` 14 pass (no residue of the actor or session IDs in any table after forget; other shopper's rows unchanged; 6 guard attacks blocked with no effect; tampered expiry detected; idempotent replay; injected failure mid-transaction rolls everything back). Mutation run: removing the owner and stale-scope checks → 2 failures, restored → 14 pass. AppTest sidebar flow passes. Full suite 274 pass; release gate 24/24 + 24/24.
- **Owner:** Abhishek Kumar (review pending; legal/DPDP compliance is NOT claimed).

## 2026-12-19 20:05 IST — Post-hackathon: perturbation suite (67 generated tasks) + redacted failure export

- **Change:** `python -m framewise perturb` (`src/framewise/evals/perturb.py`): 67 tasks generated from seed 20261219 in 9 families. Input families: text noise, negation, budget units, injection, Rx-in-text, new shopper, poisoned IDs, noisy AI search under saved filters. Data family: 4 perturbed copies of the synthetic catalogue/purchases (missing prices, unknown/missing colours, unknown band values, case/whitespace noise, duplicate frame IDs, bad timestamps, unknown frame FKs). Pass rules are written in the module docstring and were fixed before the first run. The dashboard has a new read-only tab, "Failures & redacted export", with a JSON download.
- **Result (run once, then re-run unchanged after a cache-only change):** 67/67 pass, 0 blocker/major/minor. Not trivial: every text/negation/budget task was ACCEPTed with exactly the true ops (none escaped via ASK); 4/4 perturbed datasets loaded with quarantine > 0, and recommend/search kept band, budget (unknown price never passes) and exclusions.
- **Limits:** I wrote these tasks myself. The negation family was written after the negation-scope fix (298dae6) and overlaps its tests. The labels are rule-based, not human-judged. This is not an independent or official evaluation, and 67/67 is not evidence of real-world robustness.
- **Redaction:** shopper/guest IDs → sha256 pseudonyms; internal row IDs → kind only; emails/10-digit numbers removed; numbers masked in the free-text input of prescription-like tasks; sensitive trace keys dropped (trace.redact). The tests found a redaction bug (task IDs were masked); it is fixed and tested.
- **Evidence:** tests/test_perturb.py 5 pass (seeded generation, redaction leaks, zero-blocker run, dashboard renders, dashboard lists and redacts injected failures). Full suite 279 pass. Gate 24/24 + 24/24; swap-off gate 19/24 + 5 N/A, 9/24 + 15 N/A, 0 failures.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-19 22:00 IST — Track 2 dataset: two-stage recommender (candidates + LightGBM ranker)

- **Trigger:** the organiser released the Track 2 dataset (`track2_public.zip`: 10k catalogue, 200k shoppers, 4.65M events to 3 Dec, store stock, trend posts, 19,260 test shoppers as of 4 Dec). The owner asked to integrate library-style models and has an extension until 20 Dec. Extracted to `data/track2/` and added `/data/track2/` to `.gitignore`: the parquet files were already ignored by `*.parquet`, but `shoppers.csv` (55 MB), `catalog.csv`, `test_shoppers.csv`, `stores.csv` and `trend_posts.jsonl` were not.
- **Change:** new self-contained package `src/framewise/track2/` (`data`, `metrics`, `models`, `ranker`, CLI `python -m framewise.track2 validate|submit`) and `tests/test_track2.py` (8 tests, hand-made fixture). No existing module was edited. Candidate sources: own recent views/try-ons/carts, session co-visitation item-kNN, ALS (`implicit`, optional dependency), segment popularity (size band × vision band × gender), blended face-attribute segments, 14-day and 60-day popularity. Re-ranker: LightGBM lambdarank over 43 features (source scores, the shopper's own taste shares for shape/rim/colour/material/price tier/brand, price vs their median, face-attribute purchase lifts, momentum, return rate, position in the fit window, home-store stock).
- **Rules kept:** every list is filtered to the shopper's fit window and to frames launched on or before the cutoff (52 frames launch after 4 Dec and are never recommended); lists are never padded with unfit frames; frames the shopper already ordered are excluded; `metrics.py` scores lists without importing any recommender; no LLM call, so provider cost $0.
- **Protocol:** train window cutoff 6 Nov (labels 6–19 Nov), validation cutoff 20 Nov (labels 20 Nov–3 Dec, 9,957 buyers, 28% first-time, vs 9,630 / 25% in the hidden test). Requests = all validation buyers. Hidden test labels are not in the public data and were never used. For submission the ranker is retrained on the 20 Nov window and applied as of 4 Dec.
- **Evidence (validation, hit@10 / returning / first-time, fit misses):** popular 10.0 / 9.9 / 10.3%, 0% (README reference on the hidden test: 9.4 / 9.3 / 9.7%, 13.1% fit misses); history 18.0 / 21.1 / 10.3%, 0% (reference 17.9 / 20.4 / 10.6%); history + co-visitation 18.5%; ALS alone 14.0%; history + ALS 18.5%; **ranker 23.8 / 28.2 / 12.8%, 0%**. Paired shopper bootstrap vs history (2,000 resamples): +5.84 pp, CI95 [5.17, 6.51]; first-time +2.50 pp [1.34, 3.67]. Seeds 7/11/23: 23.83 / 23.90 / 23.84%. Candidate recall (buyers with a purchased frame in the pool): 43%, which is the ceiling for this ranker.
- **Stock caveat checked:** `store_stock` is a snapshot at 4 Dec, after the validation cutoff. Store orders fall in that store's stock 73–75% in every month from Dec 2025 to Dec 2026 (app/web in home stock 11–13%), with no rise near the cutoff, so the snapshot behaves as a static store assortment and is not a leak of validation sales. Without the stock feature the ranker scores 20.6% (+2.6 pp vs history, CI95 [2.0, 3.3]) and is worse than history for first-time shoppers (−1.3 pp).
- **Consequence:** the ranker is the Track 2 champion and history is the fallback (`submit` falls back automatically and reports it). Not used yet: trend posts (rising themes), store-level stock for store-channel sessions, and post-cutoff launches.
- **Limits:** a single validation window; the 60-day popularity, ALS and covisit settings were chosen once, not tuned; numbers are on synthetic shoppers with real catalogue facts, so no real-world uplift is claimed. Time per 10 picks is measured by `submit` (see its summary JSON); compute cost per 1k shoppers is not measured.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Post-hackathon: interactive web shop (React + Three.js) over the existing skills

- **Request:** owner asked for a more interactive, shop-like UI (React/HTML/CSS, Vue, Three.js, product images) to get better recommendations.
- **Change:** `src/framewise/api.py` (FastAPI, `python -m framewise api`) forwards each route to an existing skill (`create_session`, `get_session`, `update_preferences`, `recommend_frames`, `ai_search`, `interpret_text`, `find_alternatives`, `propose_try_on`/`confirm_try_on`) and adds catalogue details to returned frame IDs. `web/` is a Vite + React + three.js (@react-three/fiber, drei) single-page app. No ranker, guard, verifier or schema module was edited.
- **Choices:** React only, not React + Vue: two UI frameworks in one page add weight and no user value. Product photos come from the `image_url`/`side_image_url` columns already in the Odin CSV (display only, never a ranking feature; loaded by the browser from the CDN, not re-hosted); no external image dataset was added. The 3D frame is parametric from catalogue shape/rim/material/colour/lens/bridge/temple, labelled illustrative; lens height is not in the data and is assumed per shape; missing sizes are drawn at labelled defaults (68% of Odin frames lack sizes). Colour and lens-tint swatches in the viewer are look-only and labelled so; they do not filter.
- **Rules kept:** every preference change is one guarded write with the click as confirmation and the current revision; lock/exclude/clear map onto the existing op kinds; a lock that conflicts with an exclusion is sent as clear + re-add, never as a silent override. Try-on stays a sandbox pending request (digest + random idempotency key per confirm). The browser identity is the synthetic shopper ID in an `X-Actor` header, same as the Streamlit UI: not authentication. The trace endpoint returns only skill name, status, elapsed ms and guard/verifier evidence.
- **Evidence:** `tests/test_api.py` 12 pass (happy path; guest → ASK for size; missing actor 401; other actor BLOCK with no revision change; opening another shopper's session BLOCK; unconfirmed and stale prefs BLOCK; extra body fields 422; unknown frame 404; out-of-snapshot try-on BLOCK; forged digest BLOCK; replay idempotent, 1 action row; search writes no preferences; only https image URLs kept; trace has no session/shopper IDs). Full suite 299 pass. Odin smoke run (local CPU, single run, not a benchmark): recommend 10/10 frames with photos in 90 ms; first AI search 3.9 s (semantic model cold load); find-similar 169 ms; try-on propose/confirm OK → PENDING_SANDBOX. Headless Chromium walk-through (welcome, picks, shape lock, 3D modal, find-similar): no console errors.
- **Not claimed:** the UI does not change ranking quality; Hit@10 is unchanged (no eval re-run needed, no ranking code touched). "Better recommendations" here means the shopper can steer the same verified ranker faster (locks, exclusions, budget, search, swap). No user testing was done.
- **Owner:** Abhishek Kumar (review pending).
- **Addendum (2026-12-20) — "Most popular" carousel:** `GET /api/popular?band=` (read-only, no session) reuses the `global_popularity` model and `verify_top10`; it is strictly in the shopper's size band when one is known, and labelled "all sizes" on the welcome page. An unknown band → 422; a failed verifier → empty list. `web/src/components/PopularCarousel.jsx` advances every 2 s; any manual change (arrows, bar, swipe, ←/→, "Up next") restarts the 2 s timer. Measured in headless Chromium on the shop page: intervals 2002–2008 ms; manual click → next auto change 2.18 s later. On the welcome page the software-rendered 3D hero delayed timers to ~2.2–2.4 s (test-browser renderer, not measured on a GPU browser). `test_popular_is_band_strict_verified_and_sorted` passes (13/13 API tests). Note: with the Odin config the champion is `global_popularity`, so the in-size carousel shows the same frames as the top picks when no filters are set.
- **Addendum (2026-12-20) — visual redesign:** owner said the UI "looks very AI-ish". Removed gradients, gradient text, emoji and unicode-glyph icons, tracked uppercase labels and decorative shadows; now white ground, near-black ink, neutral image wells, one blue accent, hairline borders, bundled Schibsted Grotesk (`@fontsource-variable`, no font CDN), inline SVG icon set (`web/src/components/Icon.jsx`). Welcome page: the "Most popular" carousel is the main picture; the procedural 3D hero was dropped. Phone layout: filters in a slide-in drawer, search on its own row. Accessible names added to every icon button. Logic, API calls and guard flow unchanged. Headless Chromium at 1440 and 400 px: no horizontal overflow, no console errors. E2E suite delegated to the "Framewise Agent B verification" session (web/e2e/); results pending, not claimed here.

## 2026-12-20 — Post-hackathon: trend themes from Track 2 posts, shown in a separate "Trends" view (Lane A, A1–A5)

- **Proposed change:** reopen the fashion extension that was CUT at the hackathon (D23: no permitted sources). The organiser has since released `trend_posts` with the Track 2 dataset, which is permitted organiser data, so no external articles were fetched and none were invented. New `src/framewise/track2/trends.py` (`python -m framewise.track2.trends --data-dir data/track2 --out artifacts/track2/trends`). It runs a deterministic pipeline over posts before the 4 Dec cut-off: on-topic filter → sentence split → stance (like / want / over it) → modifier+noun phrases → an ordered lexicon to shape/colour/material/rim/type/size/detail slots → themes, merging only sunglasses twins and detail subsets → themes with ≥ 5 posts. Each theme is matched to exact catalogue facts (frame_color families, shape/rim equality, material, lens_width ≥ 57 for oversized, lens_height ≤ 36 for slim, weight ≤ 14 for light, product-name detail words), counting only products launched before the cut-off. Order momentum is (last 14 d ÷ prior 28 d) divided by the catalogue-wide ratio. It is used only when there are ≥ 20 prior orders; otherwise the theme is "too few orders". `GET /api/trends` serves the saved output. The web shop has a new **Trends** page (header button) with theme cards (status, stance bar, matched product photos, dated post excerpts) and a price × size coverage grid where zeros are highlighted.
- **Evidence:** run on the Track 2 public data in ~12 s: 2,000 posts, 0 after the cut-off, 1,784 on topic, 42 themes kept (15 below 5 posts dropped), 9 with no catalogue product (shield, glasses chains, pearl, animal print, embellished, butterfly sunglasses, heart sunglasses, goggles, oversized shield), 5 "selling faster", 20 steady, 7 cooling. `tests/test_trends.py` has 26 tests: lexicon, stance, phrases, cut-off, off-topic, min posts, gap, post-cut-off launch, merge, segments, save, and CLI exit 2. An AST check confirms that no official-rank module (`app.py`, `rank/`, `verify/`, `swap/`, Track 2 ranker/models/data/CLI) imports trends. `recommend_frames` output is identical before and after a trends run. `tests/test_api.py` passes 14 tests, including the trends endpoint absent and present, with no `product_ids` dump. Full suite: 358 passed. Fixture eval after the change: 24/24 + 24/24, 0 blockers (`--label laneA-trends-ui`, scratch output, not committed). Headless Chromium at 1440 and 400 px: 42 cards, 9 gaps, no overflow, no console errors.
- **Consequence:** this is advisory Engine B only. It is a separate page, never feeds a ranker or the submission, and the page says so. Status labels are unscored estimates because the hidden `trends_key.json` is not available, so no trend accuracy is claimed. The Trends page shows the Track 2 catalogue, while the shop shows the Odin catalogue; the page labels this.
- **Owner questions (open):** (1) May trend signals ever enter the Track 2 ranking? They are kept out per AGENTS.md until the owner decides. (2) Should "metal" be one family covering stainless steel and titanium? Currently it is matched by material text only.
- **Also:** `framewise eval`/`run` stdout now prints Lane B's caps verdict line (`official caps: UNVERIFIED (...)`).
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Lane B entries merged (from docs/agent_b/LANE_B_LOG.md)

- **B0, web e2e suite:** `web/e2e/` Playwright: 9 specs, 14 tests, selected by role/name, failing on any console error. 14/14 pass twice; carousel intervals 2004–2005 ms. Lane A fixed findings A, B, C, D, G and H; E, F and I were left as is.
- **B1, official caps in code:** `src/framewise/evals/caps.py`. A cap that is null or not VERIFIED with a source gives UNVERIFIED; a verified cap with no measurement gives NOT MEASURED; only verified + measured gives PASS/FAIL; a cap of 0 is a real cap. Wired into the runner, bench, tournament and Track 2 reports. `tests/test_caps.py` passes 31 tests. All shipped configs report UNVERIFIED and none reports a pass. `bench --n 20` e2e p95 173.8 ms is a local measurement, not an official cap check. NOT RUN: the tournament itself (needs a LightGBM retrain).
- **B2, Track 2 app adapter:** `track2_public` loader + `config/track2_app.yaml`. `inspect` exit 0: 10,000 frames, 200,000 shoppers, 169,837 orders split 118,885 / 25,476 / 25,476; 45 frames with organiser-imputed sizes set to unknown; identity/demographic columns never read; returns not subtracted. Caveat: the organiser scores with a ±5 mm width window and the app matches size labels exactly, so app metrics on this data are **not** the organiser metric. `tests/test_adapter_track2.py` passes 21; full suite 379 passed (Lane B run). NOT RUN: `run --evaluate-only` on Track 2 (B3).
- **Lane A follow-ups from B1:** the caps line now prints in `eval`/`run` stdout; the stale hardcoded "142 passed" was removed from the dashboard.
- Full detail, evidence paths and the pre-split disclosure (`.gitignore` `/data/track2/`, Track 2 recommender entry) are in `docs/agent_b/LANE_B_LOG.md`.
- **Owner:** Abhishek Kumar (review pending).
- **Addendum (2026-12-20), size picker drawn as glasses:** the owner asked for "normal glasses instead of these shapes". Each size option is now a front-view pair of glasses (`web/src/components/GlassesFront.jsx`). All options share one mm scale and use the **median** frame width, lens width and bridge of catalogue frames in that band; `/api/meta` returns these as `band_sizes`, display only. Each option shows "N mm wide · lens L · bridge B", and the copy explains the "52 □ 18 140" arm marking. Odin medians: extra narrow 127 mm (from 9 frames), narrow 132 (31), medium 136 (96), wide 140 (74), extra wide 145 (32). Most Odin frames list no width; bands with no widths show "width not listed". Lens height is not in the data, is drawn at 0.72 × lens width, and is labelled illustrative. No fit advice is given beyond matching lens and bridge to the shopper's own glasses. `test_meta_band_sizes_are_catalogue_medians` passes (15/15 API tests). Headless Chromium at 1440 and 400 px: no overflow, no console errors. Lane B was told that e2e helpers.js:42 (`/^medium$/`) needs `/^medium\b/`.
- **Addendum (2026-12-20), size picker on a reference face:** the owner said the five drawings "look the same". The real width differences (127–145 mm) are small on their own. Public size guides (e.g. Warby Parker, Specsavers, All About Vision) say a frame should roughly match face width at the temples, so every size is now drawn to scale on **one** illustrative face, about 136 mm at the temples, the same in every card. On narrow sizes the arms angle outward to the ears; on wide sizes the frame passes the face edge. The frame shape is kept the same across sizes on purpose: the most common shape in every band is rectangle/square, so giving each size a different shape would wrongly suggest that shape follows size. The caption says the face is illustrative and that fit depends on the shopper's own face; no fit verdict is shown. Headless Chromium at 1440/400 px: no overflow, no console errors.

## 2026-12-20 — Groq as the planner provider for AI search; shop UI fixes; blue-and-white theme

- **Request (owner):**
  - Use Groq for agentic AI search and provide an env variable for the key.
  - Show the popularity carousel on the home page only.
  - Make filter choices undoable.
  - Restyle blue and white ("white on blue"), after a reference retail site.
- **Groq change:**
  - `planner.GroqPlanner` has the same contract as `BedrockPlanner`:
    - `screen_input` refuses Rx/PD/email/phone text before any call.
    - It makes at most one call (temperature 0, forced `submit_plan` tool, `max_tokens` from config, timeout from config).
    - Output is validated with the same Pydantic `IntentPlan`, then `validate_plan` (budget must appear literally in the text), then the existing deterministic `_crosscheck`.
    - It never writes; the shopper still confirms every op through the guarded `update_preferences`.
  - Selection is env-only: `FRAMEWISE_PROVIDER=groq` plus a non-empty `GROQ_API_KEY`. `FRAMEWISE_GROQ_MODEL` defaults to `llama-3.3-70b-versatile`. The key is read from `os.environ` at call time and is never stored in config, traces or reports (redacted from error text, tested).
  - `ENABLE_BEDROCK=0` now turns off **any** planner provider.
  - `interpret_text` (and therefore `ai_search`, the top search bar) uses `make_planner`. Trace step `groq_plan`, provider `groq` or `groq-SIMULATED`, path `groq`. Bedrock behaviour and names are unchanged.
  - Added `GROQ_API_KEY=` (empty), `FRAMEWISE_PROVIDER=groq` and `FRAMEWISE_GROQ_MODEL=` to the git-ignored `.env`; names only in `.env.example`. With the key empty, everything stays local (deterministic parser).
- **Data sent to Groq when enabled:** the shopper's typed query, after screening, plus the list of catalogue attribute *values* (shape, colour, material and frame-type words), the same as the Bedrock path. No catalogue rows, IDs, prices, shopper data or Rx. Odin's config says rows must never go to a provider; attribute words are not rows, but the **owner should confirm** this is acceptable for a third-party API.
- **Cost:** no Groq rate is configured, so cost is UNMEASURED (null), never 0. Tokens are recorded when a live call happens.
- **Evidence:** `tests/test_groq_planner.py` passes 16 tests, all with a fake HTTP client and no network:
  - config selection, kill switch, key never in config
  - OK plan with tokens; invented budget rejected
  - Rx/email/phone never sent
  - 401/404/429/503/timeout/error/invalid output become typed statuses with the key redacted
  - missing key or disabled makes no call
  - `interpret_text` + `ai_search` through Groq write no preferences, label `SIMULATED`, and keep the key out of the trace
  - Existing Bedrock and adversarial tests still pass (71 with these).
  - **NOT RUN:** a live Groq call. There is no key yet, so no live latency, tokens or quality are claimed.
- **Caution:** with the key set, `framewise eval`/`run` will also make live calls (they load `.env`), as Bedrock did. Use `ENABLE_BEDROCK=0` for offline, reproducible evals.
- **UI fixes:**
  - The Trends table class `.seg` collided with the size buttons, which broke the filter sidebar. Renamed to `.seg-table`.
  - The "More popular" carousel was removed from the shop page; it stays on the welcome page only. This reverses the earlier Lane B finding B at the owner's request.
  - Undo: a row of active-filter chips above the results ("Only round ×", "No gold ×", "Up to ₹… ×", "Clear all"), a "Clear" link per filter group, and "Clear all" in the panel. Every undo is a guarded `clear`/`clear_budget` write. Size can be changed but not removed, because a size is required for strict filtering; the panel says so.
- **Theme:** blue (#1f5fbf) header and welcome hero with white text, navy ink, pale-blue image wells, blue buttons/chips/counters, navy footer. The hero shows the top three most-bought frames, laid on the blue, for display only.
- **Browser checks:** headless Chromium at 1440 and 400 px:
  - welcome → shopper → lock "Round" → hide "Gold" → remove via chip → Clear all works
  - no carousel on the shop page; sidebar fits; no overflow; no console errors
- **Owner:** Abhishek Kumar (review pending).
- **Addendum (2026-12-20), Lane B B4/B5 merged and two fixes:**
  - B4: Track 2 feature build sped up about 50× with no logic change. Candidates, features and top-10 lists were identical to the saved reference in 4 runs, and a leakage check passed. B5: simulated-click feedback re-rank (`feedback_eval`), with no uplift claim. Details in `docs/agent_b/PROFILE.md` and `FEEDBACK_RERANK.md`. e2e is 15/15 with the new Trends spec.
  - **Fix (Lane B finding):** `experiment._challenger()` fitted the demo arm-B ranker on all purchases, including the test split. It now fits on `history_before("test")`. Regression test `test_challenger_is_fit_on_pre_test_history_only`. This did not affect the official rank or any reported metric.
  - **Fix:** `pyproject.toml` didn't declare what Track 2 and the web shop import. Added `track2` = pyarrow, scipy, lightgbm, implicit. A missing `implicit` silently drops ALS and changes `submit` output. `api` now also includes httpx (Groq) and scikit-learn (search fallback).
  - **Owner question (open):** the Track 2 LightGBM lift features use skin tone → frame colour, gender, age band and zone. The app adapter never reads gender or skin tone. Dropping them changes the model and needs a validation rerun.
- **Addendum (2026-12-20), Lane B B3 clean-environment proof on Track 2 (all Lane B steps done):**
  - Setup: a copy of only the files that would be pushed (no data, artifacts or .env), installed in a fresh venv with `pip install -e ".[dev,api,track2]"`: exit 0. Provider off throughout.
  - `run --evaluate-only` on Track 2: exit 0, 24/24 + 24/24, 0 blockers, caps UNVERIFIED. App Hit@10 0.0594 uses exact size bands and is not the organiser's ±5 mm metric.
  - A renamed column makes both `run` and `track2 submit` exit 2 with the column named.
  - Clean pytest: 409 passed, 7 skipped (UI/optional extras not installed).
  - `submit` → trends → `submit` gives a byte-identical `submission.csv` (sha256 68ff7ec4…7a9f98), the same as the 19 Dec pre-optimisation file, with `als_candidate_source: true`. Submit took 239.5 s, down from 657.5 s.
  - NOT RUN: `track2 validate` and the [ui]/[bedrock] extras in the clean venv.
  - Evidence: `docs/agent_b/CLEAN_RUN_TRACK2.md`.

## 2026-12-20 — Multi-select "Only" filters (any of several colours, shapes, materials, frame types)

- **Proposed change (owner request):** the shop filters allowed one "Only" value per attribute. Now the shopper can tick any number of values, for example black, brown and tortoise, or round and oval. The new guarded preference kind is `allow`, and its rule is "the frame's value is one of the ticked values". The four swap locks stay as they were (exactly one value each, taken from the favourite), so the swap invariant is unchanged. "Hide" already took many values.
- **Where enforced:**
  - `Restrictions.allows` in `schemas.py`.
  - The guard derives `allows` from the preference events, and `clear` removes them.
  - An `allow` on a value that is currently hidden is sent to REVIEW, like a lock.
  - A bad attribute, an empty value, a missing confirmation or another owner is BLOCKed with no write.
  - Filtering: `popularity.eligible_mask`, `swap/search` and `search.merge_filters` (a typed search lock outside the ticked set is a conflict, so the app ASKs).
  - Independent checkers: `verify_top10` (`ALLOW_VIOLATION`) and `check_swap`.
  - Unknown values never pass.
- **Web:** ticking a value sends one `allow`. Unticking (from the chip or the active-filter pill) clears that attribute and re-saves the rest, so each tick can be undone. A single lock saved from typed text is folded into the ticked set.
- **Evidence:**
  - `tests/test_allow_filters.py`: 14 pass (3 colours any-of with ≥2 colours shown, untick, shape+material, REVIEW on conflict, 4 invalid ops BLOCKed, owner/confirmation, unknown value, forged top-10 and forged swap caught, merge conflict, swap stays inside the set).
  - Mutation test: with the verifier rule removed, 3 tests fail.
  - Full suite: 430 passed.
  - Headless Chromium on Odin at 1440 and 400 px: 3 colours + 2 shapes ticked → 10 picks; unticking one removes only it; Clear all → 0; no overflow; 0 console errors.
- **Not done:** typed text "black ya brown" still gets a question back (the OR-intent → ASK policy, D-entry 19 Dec). Turning it into an `allow` proposal changes journey DIRTY01 and needs an owner decision.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Self-improving recommender, gated (Lane B L1–L4, merged by Lane A)

- **Change:** new `src/framewise/learning/` (`python -m framewise.learning {simulate,replay,propose,approve,rollback,status}`):
  - an in-session pairwise preference learner (design §5 R2)
  - a 5-round SIMULATED feedback study
  - a chronological replay on real purchases (frozen champion vs retrained candidate)
  - an append-only, hash-chained model registry with human approval and rollback
  - `Experiment(session_learner=...)` defaults to `additive`, so nothing served changes.
- **Evidence** (`docs/agent_b/LEARNING.md`):
  - **Pairwise learner (SIMULATED clicks):** after round 5 it beats the additive learner, +0.009 [0.006, 0.012] at w=0.15. It is not distinguishable from the simpler winner-minus-loser baseline.
  - **Replay on real purchases:** the retrained candidate passes the promotion gate in fixture windows 1/3 and Track 2 windows 0/3. The best Track 2 gain is +0.33 pp with CI above 0, below the 1 pp bar.
  - **Registry:** both real candidates are PENDING with the gate FAILED; none approved.
  - **Tests:** 51 new. I reran the full suite: 482 passed.
  - **Unchanged outputs:** `recommend_frames` under both learners; Track 2 submit sha 68ff7ec4…7a9f98.
- **Decision:** keep the additive learner as the default and keep the champion. Nothing served reads the registry yet. Wiring `Registry.resolve_champion` into the app, and adding a pairwise-choice UI event, are left to the owner.
- **Policy:** no automatic promotion. Clicks never enter the official rank. The test split is never read. No changes are generated from failure logs. No real-world uplift is claimed.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Optional "More variety" view (MMR), separate from the official list

- **Change:**
  - `src/framewise/rank/diversity.py`, scoring each pick as `λ·rel − (1−λ)·max_sim`.
  - The skill `diverse_picks` with its own labelled snapshot (model `mmr:global_popularity:lam=…`), so try-on and swap work from it.
  - The route `POST /api/session/{sid}/variety?lam=`.
  - A web toggle "Most popular / More variety", default Most popular.
- **How it works:**
  - **Relevance:** the champion's popularity score divided by the catalogue maximum, a fixed mapping that is never re-normalised per page.
  - **Similarity:** weighted equality of shape, colour, material and type. Unknown values never count as similar. No images or contours are used, and the UI says so.
  - **Pool:** only the top 50 eligible frames by relevance, so an irrelevant frame is never added for variety.
  - **Order:** position 1 is always the most popular eligible frame, and ties break on frame_id.
  - **Checks:** same band and filters, including multi-select, plus the independent `verify_top10`.
- **Evidence:**
  - **Ablation** (`python -m framewise.evals.diversity_eval`, validation only, no session filters):

    | Dataset | λ = 1 | λ = 0.8 | λ = 0.6 |
    |---|---|---|---|
    | Fixture (sha 842b5bba, n = 1571) | Hit@10 0.1770, ILS 0.299; equals official | Hit@10 0.1731 (Δ −0.004 [−0.011, +0.003]), ILS 0.262, 7.1 colours/list vs 5.9 | Hit@10 Δ −0.016 [−0.028, −0.003] |
    | ODIN (sha 035a12e6, n = 1572) | Hit@10 0.0763 (= official validation) | Hit@10 0.0732 (Δ −0.003 [−0.008, +0.001]), ILS 0.471 vs 0.539 | Hit@10 Δ −0.012 [−0.021, −0.003] |

    Lower ILS means more varied. 0 verifier violations in every cell.
  - **Tests:** `tests/test_diversity.py`, 60 pass:
    - the incremental method equals the naive oracle (8 seeds × 5 λ, with ties)
    - λ = 1 equals the popularity rank
    - the design's worked example
    - filters are obeyed
    - the official list is unchanged
    - a bad λ or another owner is BLOCKed with no snapshot
    - swap works from a variety pick
  - **Mutation check:** with the running max-similarity update removed, 33 fail.
  - **Full suite:** 560 passed.
  - **Headless Chromium** on ODIN at 1440 and 400 px: the toggle works and stays on after a filter change; hidden colours stay hidden; no overflow; 0 console errors.
- **Decision:** ship λ = 0.8 as the optional view. Its Hit@10 cost is not significant on either dataset; λ ≤ 0.6 costs significant accuracy. It is never the official list or export.
- **Also closed:** roadmap "separately test … one-eye worsening". The test exists (`test_core.py::test_swap_checker_catches_one_eye_worsening`) and was rerun.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Bandit simulation and ALS / content ablation (Lane B M1–M2, merged by Lane A)

- **Change:**
  - `learning/bandit.py`: LinUCB, ε-greedy and off-policy estimators on a synthetic logger.
  - `learning/als_ablation.py`: content kNN, ALS and a blend against the champion.
  - `11-variety.spec.js` e2e.
  - Nothing is served, and nothing was registered.
- **Evidence:**
  - **Bandit (SYNTHETIC; fixture sha 842b5bba; n = 300; 5×10 rounds):** cumulative regret is popularity 9.36, additive 7.68, pairwise 7.63, ε-greedy 7.29, LinUCB α = 0.1 7.06.
    - LinUCB keeps only about 12% of the official list.
    - The simulated taste is independent of real purchases, so this result is an upper bound.
    - Off-policy estimates are accurate only near the logging policy (clipped IPS biased low for distant policies, SNIPS closer). There are no real logs, so there is no claim for real traffic.
  - **ALS ablation (real purchases, validation only, test-split scramble test passes, missing `implicit` → explicit SKIP):**
    - Fixture: content −4.4 pp, ALS −3.1 pp, blend −1.6 pp.
    - Track 2 (sha 2ffcae2a): content −0.30 pp, ALS −0.02 pp, blend +0.57 pp [+0.33, +0.77]; warm shoppers +1.46 pp.
    - All fail the promotion gate (Δ ≥ 1 pp). Cold shoppers get the champion list (Δ 0). 0 violations.
  - **Tests:** 18 new; I reran them (pass). Lane B's full suite: 560 passed. e2e: 16/16.
  - **Track 2 submit:** byte-identical (68ff7ec4…7a9f98).
- **Decision:** keep global popularity as the champion. Serving a bandit, or a warm-only gate for the blend, would be an owner policy decision. Neither is applied.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Groq live: model switch, warm connection, budget prompt fix; ocean motion UI

- **Live Groq evidence (first real provider calls):**
  - **Model:** `llama-3.3-70b-versatile` returned HTTP 404 for the owner's key; the models available to the key were listed and the default switched to `openai/gpt-oss-120b`.
  - **Timeout:** the first TLS handshake took about 5 s on the dev network, over the 4 s limit, so every call timed out and the app fell back to the offline parser as designed.
  - **Connection fix:** one keep-alive client per process, an 8 s connect timeout (the reply limit stays at 4 s), and a warm-up at server start that sends no shopper text.
  - **Schema fix:** Groq rejected 2 of 3 replies because the model wrote `budget.max` instead of `max_amount`. The prompt now names the exact budget shape.
  - **Result:** 6 of 6 safe queries went through Groq in 0.5–0.95 s, about 595 input and 230 output tokens each, and every filter matched the request, including Hinglish "gold nahi, 2000 tak". A prompt-injection query and an Rx/email query were blocked before any call. Cost is UNMEASURED (no configured rate).
- **Ocean motion (web only):** `components/Ocean.jsx`.
  - Welcome page: layered SVG waves drift across the bottom of the blue hero into the white page, with slow light ripples, and the hero frames bob gently.
  - Shop page: a faint wave band fixed along the bottom of the screen, behind the content.
  - It uses CSS transforms only, is aria-hidden, does not block clicks, and every animation stops under `prefers-reduced-motion` (checked).
  - Headless Chromium at 1440 and 400 px: waves move, no overflow, 0 console errors.
  - A first version broke the hero frames' multiply blend (a z-index stacking context); fixed.
- **Tests:** full suite 560 passed after these changes.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Clear a chosen size; Saved frames drawer; saves are not a ranking signal

- **Clear size:**
  - New guarded preference kind `clear_size_band` (owner, revision and explicit confirmation are checked as for every write).
  - The size falls back to the shopper's size on file. With no size on file it becomes unknown: picks return ASK `SIZE_BAND_UNKNOWN` and the size picker opens. The invariant is unchanged: picks always need a size, and none is guessed.
  - `get_session` now returns `band_source` (`chosen` | `recorded` | null). The web lets you tap a chosen size again to clear it; a size on file is labelled "on file" and can be changed but not removed.
  - Bug found in the browser and fixed: on mobile, the size picker opened behind the open filter drawer. The drawer now closes when the size is cleared.
- **Saved:** the header's Saved counter was display-only. It is now a button that opens a drawer listing saved frames (open, remove, remove all). Saves stay in the browser (localStorage) and are never sent to the server.
- **Policy, stated in the drawer:** saving does NOT change ranking. The official list is purchase popularity only (Engine A). Feeding saves into the separate, bounded session view would be an owner decision.
- **Evidence:**
  - `tests/test_size_clear.py`: 4 pass (guest → ASK; known shopper → size on file; unconfirmed or other owner → BLOCK with no write; stale snapshot after clear → blocked).
  - Full suite: 564 passed.
  - Headless Chromium at 1440 and 400 px: clear → picker returns; save 2 → drawer lists 2; remove → 1; open → product dialog; 0 console errors.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Design expansion from the combined design doc (Innovations 2, 1 and 4, data-honest subsets)

- **Scope chosen:** only what our data supports. The catalogue has mm dimensions (Odin 32% coverage, fixture about 98%), attributes and prices. It has no weights, outlines, verified 3D assets, store systems or outcome labels. Not built for that reason: Innovation 3 (contour shape search), 4's live calibrated preview, 5 (store handoff/outcomes), the comfort model, and the weight constraint.
- **Innovation 2, "smallest change" (§5):**
  - `src/framewise/relax.py` and the read-only skill `suggest_relaxations` (`GET /api/session/{sid}/relaxations`).
  - When fewer than 10 frames are eligible, it returns `blocked_by` (frames held back by exactly one constraint) and one-change offers: an exact minimum budget raise, or "also show" one more value for an Only attribute.
  - It never offers a size change, removing a "Hide", or a multi-field change. Unknown values never qualify. Each offer is re-checked with `passes()`.
  - Applying an offer is a normal guarded write the shopper taps.
  - Web: a "Smallest change to see more" panel with why-not counts.
- **Innovation 2, grounded differences:** swap alternatives show "Same lens width · bridge 2 mm narrower · ₹200 more", using only values both frames have. This replaces the abstract "Style match %" (design §2: show compared differences, not match percentages).
- **Innovation 1, factual baseline (§4):** "Compare with my current pair" in the product dialog.
  - The arm code (lens □ bridge arm) is parsed and range-checked; the wrong order is rejected with a message.
  - It shows per-measurement differences, or "Not listed". There is no fit score or comfort claim, and no overall width (it can't be derived from the arm code).
  - Stored in the browser only.
- **Innovation 4, relative scale check (§7):** Lane B's `14-scale.spec.js` measures the size-picker drawings against the mm medians (2% tolerance), with deliberately broken comparisons that must fail.
  - It found a real defect: on phones the odd fifth card spanned both columns and drew extra wide 15.1% too large.
  - Fixed with a fixed per-breakpoint drawing width. Measured: equal widths at 1440, 400 and 320 px.
- **Bug found while building:** the API served sync routes on a thread pool sharing ONE sqlite connection, so a read during a guarded write gave 500 "cannot start a transaction within a transaction". `_Serialized` now runs skill calls behind one re-entrant lock. Regression test: fails without the lock, passes with it.
- **Evidence:**
  - `tests/test_relax.py`: 7 pass, including applying every offer through the guard on the fixture.
  - Lane B oracle: 240 synthetic sessions, 356 offers, 0 violations, false "no fix" 0/182, and 3 of 3 mutations of relax.py flagged (`docs/agent_b/RELAX_EVAL.md`).
  - Full suite: 590 passed. One earlier run showed 6 failures that did not reproduce on a clean rerun, most likely while Lane B ran its oracle concurrently; not hidden.
  - Headless Chromium on Odin at 1440 and 400 px: 0 results → offer "Raise budget to ₹800 (+₹700)" → 1 frame; pair compare correct; 0 console errors and 0 server 500s after the lock fix.
- **Owner:** Abhishek Kumar (review pending; design frozen at v2.1. These follow the combined doc's own rules and change no invariant).

## 2026-12-20 — Innovation 5 "Try these in store" handoff (labelled sandbox) + Lane B unmet-demand report

- **Change:** this reverses the earlier "not built" note for Innovation 5. The owner asked to increase design scope. The handoff needs no store system when built as a sandbox, so it can follow the combined doc's own rules (§8, §10).
- **What it does:**
  - The shopper shares 1–3 frames from the current verified list. The guard checks owner, explicit confirmation, current revision, idempotency key, in-band offered SKUs (`_sku_checks`), no duplicates, and at most one active code per session.
  - Shared: frame ids and the size band only. Never Rx, name or other filters.
  - The code is 8 characters from an unambiguous alphabet, lives 15 minutes and works once. Only `sha256` is stored; the code never enters traces.
  - An idempotent replay does not show the code again.
  - The owner can revoke the code before it is redeemed.
- **Associate side:**
  - Associates are synthetic `STORE-` actors. This is a role label, not authentication.
  - Each code can be redeemed once; the same associate replays, any other associate is blocked.
  - Brute-force limit: after 5 failed redeems in 15 minutes the associate is RATE_LIMITED, even with a correct code.
- **Observations:**
  - Each observation names the offered frame and an outcome:
    - `tried` must scan the offered frame
    - `substituted` needs a different, known SKU and a reason
    - `unavailable` carries no fit data
  - Fixed enums cover stage, fit issue (fit wording only, nothing clinical) and liked.
  - Idempotent by event_id. Corrections must `supersede` (once, same handoff and frame); the original is kept.
  - The outcome attaches to the scanned variant. A missing response is unknown.
  - A 4-hour observation window.
- **Boundaries:**
  - Observations are not an input to Engine A or any ranker.
  - "Forget my data" deletes handoffs and observations (`FORGET_DOMAIN`).
  - `store_handoff` is an allowed action: added to the config default and `config/fixture.yaml`.
- **Files:**
  - `repository.py` (tables `handoff`, `handoff_observation`; CHECK/UNIQUE constraints, including a unique `supersedes`)
  - `guard.py` (`handoff_*_check`), `handoff.py` (skills), app methods, 5 API routes
  - web `StoreHandoff.jsx`: shopper drawer and the `#store` associate desk
- **Evidence:**
  - `tests/test_handoff.py`: 16 pass. Covers code-once/hash-only, replay and conflict, bad lists, out-of-band, unoffered, unconfirmed, stale, cross-owner, one-active/revoke, store-only redeem with no identity in the response, expiry, the rate limit, observation rules, supersede chain, window, forget, and a mutation (guard stubbed, so a stranger redeems).
  - Full suite: 620 passed.
  - Headless Chromium on Odin at 1440 and 400 px: pick 3 (4th disabled) → code → wrong code blocked → redeem → save, correct, mark unavailable → shopper sees 2 live notes (one "corrected"). 0 console errors.
  - Lane B attack suite: pending (N3).
- **Lane B N2 unmet-demand report (design §6):** `evals/demand_report.py`, 14 tests. Accepted deviations:
  - (1) A 7th class, `thin_assortment` (1–9 frames, all shown, no budget fix), instead of mislabelling these as design gaps.
  - (2) `evidence_gap` only when unknown-fact frames could change the answer.
  - Odin group tables stay in the gitignored `artifacts/` because they are derived from restricted catalogue data; only totals are in docs.
  - Labelled SYNTHETIC/UNVERIFIED, not a forecast.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Design doc v2.2 addendum and roadmap section

- **Change:** the owner asked to record the post-hackathon work in the design and the roadmap.
  - `design_doc (1).md` gains §16, "Post-hackathon extensions (v2.2 addendum)", and its status line names the addendum. §1–15 are untouched.
  - `roadmap.md`'s "Post-hackathon design expansion" section now lists every built item with its evidence, plus 2 open items: Lane B N3 and the pending owner decisions.
- **Evidence:** every number in §16 is copied from measured runs already logged above. Nothing was re-run for this entry, and anything not measured is marked UNMEASURED or pending.
- **Consequence:** no invariant changes. The champion and official ranking are unchanged.
- **Owner:** Abhishek Kumar (review pending).

## 2026-12-20 — Handoff hardening from Lane B N3 attack findings

- **Evidence (Lane B, measured):**
  - `tests/test_handoff_attacks.py`: 44 passed and 6 strict xfails.
  - e2e `16-store-handoff`: 2/2.
  - No blockers.
- **Lane B findings and fixes:**
  - (1) Some invariants were guard-only, so a bypass could store poisoned enums or a second live record. Fixes:
    - CHECK constraints on `stage`, `issue`, `liked` and `substitution_reason`;
    - `CHECK (status <> 'REDEEMED' OR (redeemed_by AND redeemed_at NOT NULL))`;
    - a partial unique index `ux_handoff_obs_one_chain (handoff_id, offered_frame_id) WHERE supersedes IS NULL`.
    - `Repository._migrate_handoff` rebuilds older handoff tables (rename, recreate, copy) with `legacy_alter_table` on, so FK references are not rewritten. A violating row aborts the rebuild loudly instead of being dropped.
  - (2) The rate limit was per associate id only, so rotating `STORE-` ids reset it. Fix: a global cap, `REDEEM_GLOBAL_INVALID_LIMIT = 50` wrong codes across all associates per 15 minutes → `RATE_LIMITED_GLOBAL`. Trade-off accepted for a sandbox: one actor can pause all desks.
  - (3) Lost races and `ALREADY_REDEEMED` count toward an associate's lockout. Kept as intended and documented in a code comment and design §16.5.
  - (4) X-Actor is trusted identity. Already disclosed; real authentication is required before any real store.
- **Evidence after the fix:**
  - `tests/test_handoff.py`: 19 pass (+3: global cap, DB constraints without the guard, old-table migration including the FK target).
  - The live Odin database migrated on server restart. Chromium flow green at 1440 and 400 px.
  - Lane B's 7 tests that asserted the weak state now fail as expected: 6 XPASS(strict), plus 1 mutation test that expected a poisoned `stage` to be stored. Handed back to Lane B to flip. Nothing hidden.
- **Owner:** Abhishek Kumar (review pending).
- **Follow-up (same day):**
  - Lane B flipped its 7 stale expectations and added global-cap tests: at the real limit (50 over 13 rotating ids), one below the limit, and rotation under the limit, plus a legitimate 3-link correction chain under the new index.
  - `tests/test_handoff_attacks.py`: 54 passed.
  - Lane A re-ran both handoff files: 73 passed.
  - Full suite 677 passed and 0 xfailed (Lane B's run, 291 s).

## 2026-12-20 — Promote `intent_popularity` (prior browsing) as the Track 2 champion

- **Proposed change:** the owner asked for stronger recommendations. Engine A on Track 2 adds the shopper's own prior browsing (view, try-on, add-to-cart) to smoothed popularity:
  - `score = log p0(i) + γ·log(1 + Σ w_type·0.5^(age/60 d))`, with weights view 1, try-on 3, cart 5 and γ = 10.
  - Orders and returns are never intent signals.
  - Only events strictly before the cutoff count (offline: the split start; live: now).
  - Eligibility (band, locks, allows, exclusions, budget) still comes first, and the verifier still checks every list.
  - Shoppers with no browsing get the popularity list exactly.
  - Files: `rank/intent.py`, `evals/intent_tournament.py`, `framewise intent`, the adapter's `load_track2_interactions` (4 columns only; demographic columns are still never read), the `config/track2_app.yaml` champion, and the runner leaderboard.
- **Why not Odin or the fixture (measured, before building):**
  - **Odin:** popularity 0.0763 against a non-personal oracle of 0.0802 that cheats with validation labels, so at most 0.4 pp is available. Personal signals were weak or negative on the inner holdout:
    - face-shape segment: +0.2 pp
    - gender history: worse
    - shape/colour history: worse
    - family: no signal; `family_id` is mostly empty, and an apparent 42% repeat rate was missing values matching
  - **Fixture:** width closeness and owned-frame tweaks are within noise.
- **Selection protocol:**
  - Settings were chosen on an inner holdout: the last 20% of train by time, with history from the first 80% (inner Hit@10 0.0627 → 0.0842).
  - They were frozen, then checked once on validation.
  - The test split was read once after promotion, only to report.
- **Evidence (Track 2, `artifacts/eval/intent_tournament_track2_*`):**

  | Split | Popularity | intent_popularity | Δ [95% CI] | Notes |
  |---|---|---|---|---|
  | Validation | 0.0594 | 0.0872 | +2.78 pp [+2.55, +3.04] | 21,787 shopper clusters; browsed share 58.6% (0.0622 → 0.1097); not browsed unchanged 0.0555 |
  | Test, final report only | 0.0595 | 0.0898 | +3.03 pp [+2.77, +3.29] | — |

  - Gate: all 5 checks passed, with 0 violations and p95 0.48 ms.
  - App release eval on Track 2 with the new champion: 24/24 regressions, 24/24 journeys, 0 blockers, demo flow OK.
  - Leaderboard: intent 0.0872, attainable-in-band 0.1842 (vs 0.1254).
  - `tests/test_intent.py`: 8 pass. Full suite: 685 passed.
- **Consequences and limits:**
  - Odin and fixture champions are unchanged: they have no browsing data, and the app falls back to popularity with `INTENT_DATA_UNAVAILABLE_FALLBACK` if intent is configured without data.
  - Track 2 is synthetic shoppers on real catalogue facts, so this is not a claim of real-world uplift.
  - The app metric is exact-band Hit@10, not the organiser's metric. The frozen Track 2 submission file is untouched.
  - **Lane B N4 independent audit (`docs/agent_b/INTENT_AUDIT.md`, 9 tests): no leak.**
    - Events deleted, permuted or injected at or after the cutoff: 0 of 25,476 validation lists changed (0 of 10,000 sampled test lists).
    - Label permutation and resampling: 0 changed.
    - A cart injected exactly at the cutoff: 0 changed. The positive control 1 s earlier changed 25,476 of 25,476.
    - 4 mutants caught.
    - Gain with an embargo before the cutoff of 1 h / 24 h / 7 d / 30 d: +2.77 / +2.54 / +1.55 / +1.35 pp. The median gap from last browse to cutoff is 28 days.
    - Robustness (report only, no re-selection): γ 3 / 30 gives +2.12 / +2.72 pp; half-life 14 / 120 d gives +1.88 / +2.79 pp.
  - **Generator property to respect:** 95.7% of validation orders have a browse of the same frame within 1 h before the order. A per-order or rolling-cutoff evaluation would be inflated. Only the fixed split-start cutoff is valid, and no per-order-cutoff Hit@10 may be quoted. The live app uses all past events, which is legitimate, but live hit rates on this synthetic data would look better than the offline number for this reason.
  - The validation report was regenerated under the current config hash `2ac1512b3a86c8c0` (the earlier report predates the champion line). The result is identical: 0.0872, CI [+2.55, +3.04].
- **Owner:** Abhishek Kumar (review pending).
