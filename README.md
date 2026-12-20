# Ask My Portfolio

Plain-English questions about the Kestrel accounts, answered from the data with the working shown.
The model only writes SQL; DuckDB does every calculation and code formats the answer.

## Setup

Requires Python 3.11+ (DuckDB 2 needs it) and Node 20.19+ or 22.12+ (Vite 8).

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env                       # then add a Groq API key (free tier is enough)
uvicorn api:app --port 8000                # API
cd web && npm install && npm run dev       # UI on http://localhost:5173 (second terminal)
python evals/run.py                        # evals: both models, writes evals/results.md
```

`python check.py` compares the SQL views with the independent ground truth (16 checks).

## How it works

- **`views.sql`**: cleaned views over the raw CSVs (the CSVs are untouched): prices with the GB1 fix, signed
  transactions, daily cash, positions and account value, average-cost realized gains (recursive CTE), and a
  `modified_dietz(start, end)` macro. All amounts are DECIMAL; values are end of day in USD.
- **`agent.py`**: the model gets the view schemas and a few definitions, and must call exactly one tool:
  `run_query(sql, explanation)` or `cannot_answer(reason)`. It **never sees result rows**, so it cannot
  misquote or round a number. The SQL is checked with DuckDB's own parser (one SELECT, views only, no file
  access); errors (not rows) go back to the model for up to 2 retries. Code builds the answer from the rows
  (`*_usd` → `$`, `*_pct` → `%`); an empty or all-NULL result becomes "the data doesn't cover this".
- **`ground_truth.py`**: the expected answers, in plain Python over the raw CSVs (no SQL, no views).
- **`evals/run.py`**: 28 questions (the 6 from the brief plus 22 more; 4 of the 28 must be refused), scored on the
  agent's result rows against the ground truth (±1 cent, ±1e-6 for ratios).
- **`api.py`** (FastAPI, `POST /api/ask`) and **`web/`** (React + Vite): answer, explanation, SQL, rows, model picker.

## Results (Groq free tier: gpt-oss-120b vs gpt-oss-20b)

| Run | Model | Accuracy (26 shared) | Refusals | Median latency | Cost / question* |
|---|---|---|---|---|---|
| v1 | gpt-oss-120b | 24/26 | 4/4 | 0.82s | $0.00043 |
| v1 | gpt-oss-20b | 22/26 | 4/4 | 0.74s | $0.00024 |
| v2 | gpt-oss-120b | 23/26 (+2/2 new) | 3/4 | 0.84s | $0.00042 |
| v2 | gpt-oss-20b | 24/26 (+2/2 new) | 3/4 | 0.91s | $0.00024 |

\*Estimated at Groq's list prices; the free tier itself cost $0. Latency excludes rate-limit waits.
v2 renamed confusing columns (see Q3 below) and added two questions *after* v1 to test that the fix
generalises. Full per-question results: `evals/results_prompt_v1.md`, `evals/results_v2.md`.
Accuracy moved by ±1–2 questions between runs on questions v2 did not touch, so one run per configuration
cannot separate small improvements from noise.

## Written analysis

**1. Hand check: which account had the highest Q3 2026 return?** Agent: ACC-3, +1.76%.
Q3 starts from the 2026-06-30 close (D = 92 days). ACC-3 (EUR) deposited €36,000 on 07-14 (d = 14) at
1.0631 = $38,271.60, weight (92 − 14)/92 = 0.8478:
R = (245,623.53 − 203,197.82 − 38,271.60) / (203,197.82 + 0.8478 × 38,271.60) = 4,154.12 / 235,645.48 = **+1.76%**.
Same method for the others: ACC-1 −3.20% ($103,000 on 09-24), ACC-2 −6.51% (−$22,100 on 09-02),
ACC-4 −8.17% (£32,200 on 08-21). ACC-3 is highest. A naive end ÷ start would have picked ACC-1 (+44.4%).

**2. $50,000 deposited the day before quarter end.** Start $100,000; the investments earn 2%; the user adds
$50,000 on day 91 of 92; end value $152,000. Naive: 152,000 / 100,000 − 1 = **+52%**.
Modified Dietz: (152,000 − 100,000 − 50,000) / (100,000 + 1/92 × 50,000) = 2,000 / 100,543 = **+1.99%**.
The deposit is not performance; it barely enters the denominator because it was invested for one day.

**3. What the agent gets wrong most often: picking a plausible but wrong column or concept.** In v1, 4 of 6
failures came from `signed_amount_usd`: fees came back as −$363.23, and one unrealized-gain query flipped the
cost basis and gave $1.59M instead of −$9,800.18 with an otherwise correct method. 20b also read "market
value" as the `market_value_usd` holdings column and dropped $379,592.88 of cash. Fix: make the wrong choice
look wrong. v2 renamed the columns (`cash_change_usd`, `holding_value_usd`) and defined "market value"
(includes cash); those errors disappeared in v2. What remains: 120b computed buys minus sale proceeds as cost
basis (total gain, $3,221.86, not unrealized), once relabelled the realized gain as `tax_owed_usd` instead of
refusing, and 20b sometimes produced tool calls Groq could not parse. Next fixes are listed below.
The scorer checks *that* the agent refused, not *why*: 20b once refused 2025 with a wrong reason.

**4. Data and brief issues, and my assumptions.**
- **GB1 prices are in pence** (1354 vs a £13.54 trade on 04-16). Divided by 100 in `v_prices`; CSVs untouched.
- **T0127 is a 31.47 CHF fee with no CHF rate.** Left out of USD totals and of ACC-3's cash; reported separately.
- **"The bond fund … in 2025":** no 2025 data (starts 2026-01-02) and two bond funds (USBF, EUBF). Refused.
- **"Market value of all accounts" includes cash** ($1,011,411.53; holdings only: $631,818.64).
  Equity share uses the same total: 75.59% (79.37% of holdings only).
- **Realized gain** uses each buy's and the sale's own FX rate: $13,022.04 (local gain × sale-date FX: $13,737.81).
- **Q3 starts from the 06-30 close**; flows count in (start, end], weighted by calendar days; valuation is end of
  day; same-day trades are ordered by `txn_id`. Q2's fee (charged 07-01) therefore falls in Q3.
- **"2026" means the data available** (01-02 to 11-30). Selling more units than held is treated as a data error.

## further works

- Put cost basis and unrealized gain in `v_daily_positions` so the model never derives cost basis itself.
- Add the CHF caveat in code (whenever a query sums fees or all transaction types) instead of relying on the model.
- Prompt definitions for year-to-date and for "never answer a different quantity under the asked-for name".
- Repeat each eval case 3+ times and report pass rates; measure prompt-only vs rename-only separately.
- Score refusal reasons, add tests for the views (e.g. buy-after-sell average cost), handle small talk politely.

## AI use

Built with Claude (planning, data checks, code and README drafts, reviewed and run by me).
Logs are in [`ai-logs/`](ai-logs/).
