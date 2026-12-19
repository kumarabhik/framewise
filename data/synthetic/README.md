# Framewise synthetic development data — v2.1

Entirely fictional, generated locally. NOT the Vision Hack ODIN download, NOT Lenskart's actual catalogue, and NOT a claim about real customers, prescriptions, sales, fitting outcomes, or official score. No real participant records or imagery were used. Reported scale (757 products and 10,471 purchases) is taken from the discussion, not independently verified. Column names and size cutoffs are our development adapter, not the official schema.

## Files

- catalog.csv: 757 exact frame variants, about 250 product families. shape, colour, material, frame_type, frame_width_mm, lens_width_mm (A), bridge_mm (synthetic DBL), temple_length_mm, size_band and frame-only INR price. No real stock or images; some optional measurements deliberately missing.
- shoppers.csv: 7,000 fictional shopper profiles with face_size, face_width_mm, separate OD/OS SPH/CYL/AXIS, binocular and sometimes monocular PD, optional lens index and budget. No names, gender or racial labels.
- purchases.csv: 10,471 dated observed purchases, shopper and frame foreign keys, historical price and a synthetic size-match flag. Repeated shoppers and a few deliberately out-of-band historical targets.
- synthetic_eyewear_purchases.csv: denormalized join for inspection/import, NOT a precomputed training feature matrix.
- shopper_tasks.csv: 20 explicit regression scenarios (some skill-level, not 20 completed end-to-end tasks). Expected results are requirements, not executed tests.
- summary.json: computed descriptive checks and preliminary restricted swap coverage.
- generate_data.py: fixed-seed numpy/pandas generator. Python 3.11+ recommended; run from any directory. Regeneration overwrites fixtures in its own directory.
- FRAMEWISE_V2_1_FREEZE.md: minimal implementation patch / precedence.

## Synthetic assumptions, not official rules

- Width band: small <=132 mm; medium 133–140 mm; large >=141 mm. Customer face_size is provided. Hard filter candidate size_band == shopper face_size. Replace mapping with official policy if obtained. Do not reverse-engineer or guess official band cutoffs.
- Purchase choices are probabilistically sampled with latent style preferences, long-tail popularity, size alignment, affordability, prior purchase similarity and mild prescription/size association. These correlations are designed, not measured. Latent generation variables are intentionally omitted from output query fields.
- A few historical purchases intentionally fall outside the band: count these as misses in all-request Hit@10; separately report attainable targets. Never relax the mandatory filter.
- Strong-minus descriptive count: at least one SPH <= -4.00 D, arbitrary analysis screen, not a diagnosis or clinical severity definition. Optical coverage count is deliberately conservative: both SPH negative, both CYL zero, known PD, measured A and DBL, already in band. Screen horizontal edge estimate >=3 mm (arbitrary fixture cohort), look for at least 1 mm better alternative with all four exact style locks, budget and band. Unknown index defaults to labelled *illustrative* 1.5 in this analysis. This is not a predicted return probability or a validated optical warning. The coverage script requires no per-eye worsening and at least 1 mm improvement in the maximum of both horizontal estimates; the implemented checker must additionally reject unsupported or unverified cases.
- The first profile SYN00001, FW0001 and FW0002 are deliberate demo cases. Both frames medium size, same rectangle/black/acetate/full-rim attributes, A/DBL 54/18 vs 49/18, PD 60, symmetric -6 sphere, 1.5 assumed index. They are not guaranteed to appear in trained top ten; use a clearly named catalogue-selection demo in addition to the actual ranker. FW0004 is small, a negative reservation test. Demo cases must not tune test performance.
- No stock data, actual returns, medical outcomes, fashion sources or customer photos are supplied. Do not invent any of these or call a test booking confirmed.

## Training and evaluation

1. Read the normalized tables. Sort events by timestamp; use the provided chronological train/validation/test splits as a **synthetic** default, not the official split. Equal timestamps stay together.
2. Build conditional popularity counts and prior features only from strictly earlier timestamp events, excluding contemporaneous rows. For training event features use rolling counts; for fixed validation/test scoring use frozen training/approved pre-cutoff history only. Never use target purchase columns or future user purchases. For a cold user, fall back to population/context prior.
3. Score the whole eligible catalogue at validation and held-out test; choose model once using validation (paired uncertainty vs popularity). Keep a separate report for cold users, repeat users and ineligible historical targets. Do not use synthetic gains as evidence of real-world improvement. ALS only if repeat coverage supports it.
4. For per-candidate features join product metadata to each candidate ID; in the flat join the product attributes are the purchased target, not shopper preferences. The label is frame_id. size_band_match, purchase_price_inr and target-side fields must NOT be query inputs or direct leakage.
5. Report Hit@10 across all eligible test requests as specified by your official protocol when known; also report all-request Hit@10 and in-band coverage. Test guard separately, run 20 full scripted shopper journeys in the actual implementation, and capture time/cost/traces. This dataset contains no measured scores.
6. All files are safe fictional development fixtures; use actual event data only in the authorised environment with mentor permission.

## Regeneration
```bash
python -m pip install numpy pandas
python generate_data.py
```
