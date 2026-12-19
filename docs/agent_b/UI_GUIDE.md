# Framewise UI — step-by-step guide (with a real example)

Open **http://localhost:8501**. Everything here is synthetic test data. Every example below was produced by the real app on 19 Dec 2026 (shopper `SYN00001`, fixture data); nothing is made up.

## First, what you are looking at

- **The 10 picks are not "10 personalisations".** They are the **10 most-purchased frames that fit your frame size** and pass your filters (budget, exclusions). That popularity model won our tests against every "smarter" model, so it's the default. Personal ranking only happens if you switch on *A/B demo mode* and land in arm B.
- **Regret Swap = "before you commit, is there a better version of the frame you love?"** You pick your favourite and tick the features you **won't give up** (shape, colour, material, frame type: the "locks"). The app then searches for a different frame that keeps **every locked feature** and is better for you in one way:
  - **Lens view (illustrative):** for a strong prescription, a frame whose lens edges would be thinner, by simple geometry (not a promise of real lens thickness).
  - **Cheaper:** same locked features, lower frame price.
  - **Closer width:** same features, closer to a frame width you prefer.

  An independent checker re-verifies every suggestion. Your locks are **never** loosened. If nothing qualifies, it says so and shows where the search ran dry. You can always **keep your choice**.

## Step by step

### Step 1 — Who is shopping? (left sidebar)
Choose **SYN00001** (a returning shopper with history and a prescription) or **GUEST (new shopper)** → **Start session**.
The header shows *Shopper*, *Frame size*, *Budget*, *Prescription on file*.
> Example: SYN00001 → Frame size **medium**, Budget **Not specified**, with "On file: ₹2,500" under the budget box (the declared budget isn't applied until you confirm it).

### Step 2 — Tell us your size and style (all optional except size)
- **Frame size**: already filled for SYN00001 (medium). A guest must choose one, then press *Set my frame size*.
- **Exclude**: e.g. attribute `colour`, value `gold` → *Add exclusion*.
- **Budget**: press *Set budget* to confirm the pre-filled ₹2,500, or type a new amount. *Remove budget* clears it.
- **Or type it in words** (expander *Describe what you want in words*): `gold nahi, 2500 tak` → *Interpret*. It **proposes** chips, and nothing changes until you click each *Confirm* chip.
> Example (real): `gold nahi, 2500 tak` → proposed **exclude colour gold** and **budget ₹2,500** → both confirmed → header shows Budget ₹2,500.

Every save is checked by the safety guard first. If you change something later, older picks are cleared and you press *Recommend* again.

### Step 3 — Your top picks
Press **Recommend** → up to 10 frames, each with plain reasons ("Bought N times…", "In your frame size…", "within your budget…").
> Example (real, SYN00001 with no filters): FW0251, FW0205, FW0118, FW0129, FW0382, FW0415, FW0291, FW0279, FW0093, FW0757.
If fewer than 10 fit your filters, it says so and **does not pad** the list.

### Step 3 (alternative) — 🔎 AI search: describe it in your own words
Open **AI search** under the *Recommend* button, type, press **AI search**. The result replaces the top-picks list, and Steps 4–5 work on it unchanged (same checker, same guard).
- Words it understands exactly (colour, shape, material, rim type, "no …", "… nahi", "under/tak ₹…") become filters **for this search only**. To keep them, save them in Step 2.
- Vague style words ("sleek", "retro") only **reorder** frames by meaning, using a small model on this computer. Nothing is filtered out.
- Your size, saved budget and saved exclusions always apply. A clash with a saved lock gets a question, never a silent change.
- Unclear text ("black or brown", "gold nahi par gold chahiye", "nothing too flashy") gets a question back and no list.

| You type | What happens (real, SYN00001, local MiniLM) |
|---|---|
| `gold nahi, 2500 tak` | filters *exclude colour gold, budget ₹2,500* → FW0134 (rectangle grey metal ₹1,999), FW0494, FW0127… ordered by popularity ("No style words left after filters") |
| `roundish golden` | filter *lock colour gold*; "roundish" ranks round frames first → FW0070, FW0251, FW0348 (all round, gold) |
| `something sleek for office` | no filters, meaning only → FW0369 (rectangle clear metal), FW0503, FW0129 (all rectangles) |
| `black or brown` | ❓ "Pick one value per attribute (for example black OR brown), or search twice." No list. |

Measured on 40 labelled synthetic queries: on 10 held-out ones, AI search equals plain filtering for explicit queries and roughly doubles precision for vague ones (0.66–0.72 vs 0.34). Details and caveats: `docs/DECISIONS.md` (2026-12-19 19:20 entry).

### Step 4 — Tap what you love, then compare (Regret Swap)
1. **Your favourite**: choose one of your 10.
2. Tick the locks you won't give up (e.g. *lock shape = round*).
3. **Find a verified alternative**, and read the result.

Three real outcomes:

| You chose | Locks | Result | What it means |
|---|---|---|---|
| **FW0118**: round, black, ₹2,499 | shape = round, colour = black | **FW0055**: round, black, **₹1,299** (cheaper fallback) | Same look you insisted on, ₹1,200 less (frame price only; lenses not included). |
| **FW0001** (tick *Use labelled catalogue-selection demo (FW0001)*): rectangle, black, acetate, full-rim, ₹1,999, 139 mm | all 4 | **FW0002**: identical features, ₹2,199, 136 mm (lens-view suggestion; also FW0279 at ₹1,299) | For SYN00001's −6.00 prescription the illustrative lens-edge difference is **1.83 mm**. It's labelled *illustrative geometry; an optician must assess real thickness*. Same-scale outlines are shown. |
| **FW0205**: cat-eye, clear, acetate, full-rim | all 4 | **No match** | No other frame in your size has all four features. You see the filter funnel (how many frames survived each filter) and tips, e.g. "untick one lock". |

Then either **Keep my choice** (nothing changes) or carry the alternative into Step 5. *Independent checker: passed ✅* confirms the suggestion was re-verified.

### Step 5 — Request a store try-on (demo sandbox)
1. **Frame to try on**: your favourite, or the alternative you were offered.
2. **Propose request** → it shows exactly what will be saved.
3. **I confirm this request** → safety check → saved as a **pending sandbox request**.
> Example (real): FW0205 → "Request an in-store try-on of FW0205 (sandbox pending request, NOT a booking; stock unchecked)" → confirmed → status `PENDING_SANDBOX`, stock `unchecked`.

No real store is contacted and no stock is reserved. Pressing confirm twice, letting another shopper confirm your request, or picking a frame outside your size is **blocked**. Expand **trace** to see every checked step.

### Optional — A/B demo mode
Switch on *A/B demo mode* → *Show my arm's recommendations*. Arm A is the normal list; arm B is personalised from your past purchases. In arm B, **❤️ Like / 👎 Dislike / 👀 Click** re-score the list toward what you liked (only among frames you're eligible for). It's a demo with synthetic data, not proof that personalisation works better.

## 60-second walkthrough to try now
1. SYN00001 → *Start session*.
2. Words: `gold nahi, 2500 tak` → *Interpret* → confirm both chips.
3. *Recommend*.
4. Favourite **FW0118** → tick *shape* and *colour* → *Find a verified alternative* → see **FW0055 (₹1,299)** → *Keep my choice* or move on.
5. Step 5: choose FW0055 → *Propose request* → *I confirm this request* → expand *trace*.
6. Try *I confirm* again → **blocked** (already used).

(If your filters change the top 10 so FW0118 isn't listed, pick any round or black frame and lock one or two features; results depend on what's eligible.)
