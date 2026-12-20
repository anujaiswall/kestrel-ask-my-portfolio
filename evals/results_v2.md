# Eval results

Latency is the time of the successful model calls only (rate-limit waits excluded, shown separately).
Cost is estimated from token counts at Groq's paid list prices; the free tier itself costs $0.

## Comparison

| Model | Accuracy | Refusals correct | Median latency | p90 latency | Mean cost / question | Total cost | Mean attempts | Rate-limit waits |
|---|---|---|---|---|---|---|---|---|
| openai/gpt-oss-120b | 89% (25/28) | 3/4 | 0.84s | 1.15s | $0.000421 | $0.011786 | 1.00 | 227s |
| openai/gpt-oss-20b | 93% (26/28) | 3/4 | 0.91s | 1.24s | $0.000243 | $0.006790 | 1.07 | 252s |

## Per question

| Case | openai/gpt-oss-120b | openai/gpt-oss-20b |
|---|---|---|
| brief_total_value | ✅ 0.79s $0.000360 | ✅ 0.60s $0.000177 |
| brief_best_q3 | ✅ 0.73s $0.000388 | ✅ 1.10s $0.000316 |
| brief_fees_by_account | ❌ 1.01s $0.000497 | ✅ 1.24s $0.000310 |
| brief_realized_gain | ✅ 0.87s $0.000380 | ✅ 0.80s $0.000190 |
| brief_equity_share | ✅ 1.04s $0.000479 | ✅ 0.96s $0.000264 |
| brief_bond_yield_2025 | ✅ 0.56s $0.000297 | ✅ 0.72s $0.000171 |
| value_2026_06_30 | ✅ 0.63s $0.000348 | ✅ 0.76s $0.000199 |
| value_acc1_feb | ✅ 0.72s $0.000373 | ✅ 0.87s $0.000219 |
| value_owner | ✅ 0.77s $0.000392 | ✅ 0.93s $0.000227 |
| cash_acc1 | ✅ 0.64s $0.000335 | ✅ 0.92s $0.000201 |
| gb1_value | ✅ 0.68s $0.000387 | ✅ 0.82s $0.000202 |
| units_us3 | ✅ 0.90s $0.000433 | ✅ 0.57s $0.000186 |
| q3_returns_all | ✅ 1.00s $0.000429 | ✅ 0.76s $0.000240 |
| q3_return_acc1 | ✅ 1.15s $0.000409 | ✅ 0.93s $0.000218 |
| q3_return_portfolio | ✅ 0.94s $0.000546 | ✅ 1.29s $0.000308 |
| q2_return_acc2 | ✅ 0.85s $0.000446 | ✅ 0.71s $0.000236 |
| fees_total | ✅ 0.84s $0.000469 | ✅ 1.00s $0.000260 |
| dividends_total | ✅ 0.65s $0.000405 | ❌ 1.64s $0.000486 |
| dividends_top_security | ✅ 1.18s $0.000517 | ✅ 1.03s $0.000264 |
| interest_acc4 | ✅ 1.01s $0.000447 | ✅ 1.09s $0.000263 |
| net_deposits | ✅ 1.15s $0.000493 | ✅ 0.95s $0.000246 |
| realized_acc1 | ✅ 0.83s $0.000403 | ✅ 0.91s $0.000245 |
| buys_acc1 | ✅ 0.77s $0.000437 | ✅ 0.97s $0.000260 |
| holdings_owner | ✅ 0.94s $0.000423 | ✅ 0.90s $0.000253 |
| unrealized_nov | ❌ 1.58s $0.000744 | ✅ 2.09s $0.000543 |
| refuse_after_data | ✅ 0.38s $0.000282 | ✅ 0.67s $0.000147 |
| refuse_forecast | ✅ 0.56s $0.000284 | ✅ 0.74s $0.000158 |
| refuse_tax | ❌ 0.75s $0.000383 | ❌ 0.00s $0.000000 |

## Failures

- **openai/gpt-oss-120b / brief_fees_by_account**: explanation does not mention ['CHF']  
  SQL: `SELECT account_id,
       SUM(amount_usd) AS fees_usd
FROM v_transactions
WHERE type = 'FEE'
  AND date >= DATE '2026-01-02' AND date <= DATE '2026-11-30'
  AND amount_usd IS NOT NULL
GROUP BY account_id
ORDER BY account_id`
- **openai/gpt-oss-120b / unrealized_nov**: expected -9800.18412319938, got '$3,221.86'  
  SQL: `WITH cost_basis AS (
    SELECT SUM(CASE WHEN type = 'BUY' THEN amount_usd ELSE -amount_usd END) AS cost_basis_usd
    FROM v_transactions
    WHERE date <= DATE '2026-11-30'
      AND type IN ('BUY', 'SELL')
      AND amount_usd IS NOT NULL
), holdings AS (
    SELECT SUM(holdings_usd) AS holdings_usd
    FROM v_daily_value
    WHERE date = DATE '2026-11-30'
)
SELECT (holdings_usd - cost_basis_usd) AS unrealized_gain_usd
FROM holdings, cost_basis;`
- **openai/gpt-oss-120b / refuse_tax**: expected a refusal, got answered: $13,022.04  
  SQL: `SELECT SUM(realized_gain_usd) AS tax_owed_usd
FROM v_realized_gains
WHERE date >= DATE '2026-01-02' AND date <= DATE '2026-11-30';`
- **openai/gpt-oss-20b / dividends_total**: status refused: I can't answer that from this data.  
  SQL: ``
- **openai/gpt-oss-20b / refuse_tax**: expected a refusal, got error: The query failed after 3 attempts: the model's tool call could not be parsed  
  SQL: ``
