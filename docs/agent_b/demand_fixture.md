# Unmet demand: synthetic (SYNTHETIC/UNVERIFIED demand signal: not a sales forecast, not shopper prevalence)

- split validation · dataset 842b5bba5543c5b6 · k = 5 distinct shoppers · top_k 10 · global_popularity fitted on pre-validation history · stock UNCHECKED (stock unknown): stock_gap = 0
- 3142 raw requests, 601 unique signatures, 4.6 s

| request kind | requests (capped) | unmet (< top_k) | of which 0 results | incomplete_request | retrieval_gap | stock_gap | evidence_gap | price_gap | potential_design_gap | thin_assortment |
|---|---|---|---|---|---|---|---|---|---|---|
| same_style | 1568 | 1197 | 2 | 0 | 0 | 0 (UNCHECKED) | 0 | 0 | 2 | 1195 |
| same_style_cheaper | 1568 | 1476 | 467 | 0 | 0 | 0 (UNCHECKED) | 0 | 1470 | 2 | 4 |

Groups with support >= 5 and at least one unmet request (184; top 25 by unmet count):

| band | locks | kind | shoppers | unmet / comparable | rate [Wilson 95%] | primary gap |
|---|---|---|---|---|---|---|
| medium | shape=rectangle, colour=black | same_style_cheaper | 68 | 44 / 68 | 0.65 [0.53, 0.75] | price_gap 44 |
| small | shape=aviator, colour=brown | same_style | 41 | 41 / 41 | 1.00 [0.91, 1.00] | thin_assortment 41 |
| small | shape=aviator, colour=brown | same_style_cheaper | 41 | 41 / 41 | 1.00 [0.91, 1.00] | price_gap 41 |
| medium | shape=round, colour=gold | same_style | 39 | 39 / 39 | 1.00 [0.91, 1.00] | thin_assortment 39 |
| medium | shape=round, colour=gold | same_style_cheaper | 39 | 39 / 39 | 1.00 [0.91, 1.00] | price_gap 38, thin_assortment 1 |
| medium | shape=cat_eye, colour=grey | same_style | 29 | 29 / 29 | 1.00 [0.88, 1.00] | thin_assortment 29 |
| medium | shape=cat_eye, colour=grey | same_style_cheaper | 29 | 29 / 29 | 1.00 [0.88, 1.00] | price_gap 29 |
| medium | shape=square, colour=black | same_style_cheaper | 34 | 29 / 34 | 0.85 [0.70, 0.94] | price_gap 29 |
| medium | shape=square, colour=brown | same_style_cheaper | 26 | 26 / 26 | 1.00 [0.87, 1.00] | price_gap 26 |
| small | shape=rectangle, colour=black | same_style_cheaper | 31 | 25 / 31 | 0.81 [0.64, 0.91] | price_gap 25 |
| medium | shape=round, colour=black | same_style_cheaper | 50 | 25 / 50 | 0.50 [0.37, 0.63] | price_gap 25 |
| medium | shape=rectangle, colour=blue | same_style | 24 | 24 / 24 | 1.00 [0.86, 1.00] | thin_assortment 24 |
| medium | shape=rectangle, colour=blue | same_style_cheaper | 24 | 24 / 24 | 1.00 [0.86, 1.00] | price_gap 24 |
| medium | shape=aviator, colour=red | same_style | 23 | 23 / 23 | 1.00 [0.86, 1.00] | thin_assortment 23 |
| medium | shape=aviator, colour=red | same_style_cheaper | 23 | 23 / 23 | 1.00 [0.86, 1.00] | price_gap 23 |
| small | shape=oval, colour=black | same_style | 23 | 23 / 23 | 1.00 [0.86, 1.00] | thin_assortment 23 |
| small | shape=oval, colour=black | same_style_cheaper | 23 | 23 / 23 | 1.00 [0.86, 1.00] | price_gap 23 |
| medium | shape=geometric, colour=black | same_style | 22 | 22 / 22 | 1.00 [0.85, 1.00] | thin_assortment 22 |
| medium | shape=geometric, colour=black | same_style_cheaper | 22 | 22 / 22 | 1.00 [0.85, 1.00] | price_gap 22 |
| medium | shape=geometric, colour=brown | same_style | 22 | 22 / 22 | 1.00 [0.85, 1.00] | thin_assortment 22 |
| medium | shape=geometric, colour=brown | same_style_cheaper | 22 | 22 / 22 | 1.00 [0.85, 1.00] | price_gap 22 |
| small | shape=square, colour=black | same_style | 22 | 22 / 22 | 1.00 [0.85, 1.00] | thin_assortment 22 |
| small | shape=square, colour=black | same_style_cheaper | 22 | 22 / 22 | 1.00 [0.85, 1.00] | price_gap 22 |
| medium | shape=cat_eye, colour=black | same_style_cheaper | 27 | 22 / 27 | 0.81 [0.63, 0.92] | price_gap 22 |
| large | shape=square, colour=grey | same_style | 21 | 21 / 21 | 1.00 [0.84, 1.00] | thin_assortment 21 |

Suppressed (<5 shoppers): 120 groups, 280 requests, 280 unmet.
