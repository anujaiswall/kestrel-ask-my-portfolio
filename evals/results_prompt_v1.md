# Eval results

Latency is the time of the successful model calls only (rate-limit waits excluded, shown separately).
Cost is estimated from token counts at Groq's paid list prices; the free tier itself costs $0.

## Comparison

| Model | Accuracy | Refusals correct | Median latency | p90 latency | Mean cost / question | Total cost | Mean attempts | Rate-limit waits |
|---|---|---|---|---|---|---|---|---|
| openai/gpt-oss-120b | 92% (24/26) | 4/4 | 0.82s | 1.33s | $0.000426 | $0.011088 | 1.00 | 183s |
| openai/gpt-oss-20b | 85% (22/26) | 4/4 | 0.74s | 1.10s | $0.000239 | $0.005984 | 0.96 | 155s |

## Per question

| Case | openai/gpt-oss-120b | openai/gpt-oss-20b |
|---|---|---|
| brief_total_value | ✅ 1.01s $0.000404 | ❌ 0.89s $0.000215 |
| brief_best_q3 | ✅ 0.73s $0.000449 | ✅ 0.68s $0.000177 |
| brief_fees_by_account | ❌ 1.39s $0.000618 | ❌ 1.58s $0.000399 |
| brief_realized_gain | ✅ 0.80s $0.000392 | ✅ 0.79s $0.000191 |
| brief_equity_share | ✅ 0.89s $0.000447 | ✅ 1.28s $0.000269 |
| brief_bond_yield_2025 | ✅ 0.64s $0.000280 | ✅ 0.78s $0.000178 |
| value_2026_06_30 | ✅ 0.72s $0.000336 | ✅ 0.72s $0.000212 |
| value_acc1_feb | ✅ 0.69s $0.000415 | ✅ 0.75s $0.000194 |
| value_owner | ✅ 0.56s $0.000364 | ✅ 0.53s $0.000196 |
| cash_acc1 | ✅ 0.51s $0.000311 | ✅ 0.74s $0.000195 |
| gb1_value | ✅ 0.68s $0.000381 | ✅ 0.74s $0.000200 |
| units_us3 | ✅ 1.01s $0.000475 | ✅ 0.63s $0.000173 |
| q3_returns_all | ✅ 1.04s $0.000462 | ✅ 0.92s $0.000320 |
| q3_return_acc1 | ✅ 0.83s $0.000400 | ✅ 0.67s $0.000254 |
| q3_return_portfolio | ✅ 0.80s $0.000435 | ✅ 1.26s $0.000418 |
| q2_return_acc2 | ✅ 0.94s $0.000472 | ✅ 0.65s $0.000237 |
| fees_total | ✅ 1.33s $0.000562 | ❌ 0.66s $0.000260 |
| dividends_total | ✅ 0.88s $0.000371 | ✅ 0.79s $0.000270 |
| dividends_top_security | ✅ 1.14s $0.000491 | ✅ 0.92s $0.000332 |
| interest_acc4 | ✅ 1.72s $0.000486 | ✅ 1.10s $0.000372 |
| net_deposits | ✅ 0.92s $0.000427 | ✅ 0.72s $0.000244 |
| realized_acc1 | ✅ 0.76s $0.000341 | ✅ 0.51s $0.000208 |
| unrealized_nov | ❌ 1.77s $0.000911 | ❌ 0.00s n/a |
| refuse_after_data | ✅ 0.27s $0.000271 | ✅ 0.25s $0.000142 |
| refuse_forecast | ✅ 0.49s $0.000280 | ✅ 0.36s $0.000152 |
| refuse_tax | ✅ 0.82s $0.000309 | ✅ 0.38s $0.000175 |

## Failures

- **openai/gpt-oss-120b / brief_fees_by_account**: wrong or missing for ['ACC-1', 'ACC-2', 'ACC-3', 'ACC-4']  
  SQL: `SELECT account_id,
       SUM(signed_amount_usd) AS fees_usd
FROM v_transactions
WHERE date >= DATE '2026-01-02' AND date <= DATE '2026-11-30'
  AND type = 'FEE'
  AND signed_amount_usd IS NOT NULL
GROUP BY account_id
ORDER BY fees_usd DESC;`
- **openai/gpt-oss-120b / unrealized_nov**: expected -9800.18412319938, got '$1,590,375.66'  
  SQL: `WITH buys AS (
    SELECT account_id, security_id, SUM(signed_amount_usd) AS total_buy_usd
    FROM v_transactions
    WHERE date <= DATE '2026-11-30' AND signed_units > 0
    GROUP BY account_id, security_id
),
cost_sold AS (
    SELECT account_id, security_id, SUM(cost_usd_sold) AS total_cost_sold_usd
    FROM v_realized_gains
    WHERE date <= DATE '2026-11-30'
    GROUP BY account_id, security_id
),
cost_basis AS (
    SELECT b.account_id, b.security_id,
           COALESCE(b.total_buy_usd, 0) - COALESCE(cs.total_cost_sold_usd, 0) AS cost_basis_usd
    FROM buys b
    LEFT JOIN cost_sold cs USING (account_id, security_id)
),
positions AS (
    SELECT account_id, security_id, market_value_usd
    FROM v_daily_positions
    WHERE date = DATE '2026-11-30'
)
SELECT SUM(p.market_value_usd - COALESCE(cb.cost_basis_usd, 0)) AS total_unrealized_gain_usd
FROM positions p
LEFT JOIN cost_basis cb USING (account_id, security_id);`
- **openai/gpt-oss-20b / brief_total_value**: expected 1011411.53, got '$631,818.64'  
  SQL: `SELECT SUM(holdings_usd) AS total_market_value_usd FROM v_daily_value WHERE date = DATE '2026-09-30';`
- **openai/gpt-oss-20b / brief_fees_by_account**: wrong or missing for ['ACC-1', 'ACC-2', 'ACC-3', 'ACC-4']  
  SQL: `SELECT account_id, SUM(signed_amount_usd) AS fee_usd
FROM v_transactions
WHERE date BETWEEN DATE '2026-01-02' AND DATE '2026-11-30'
  AND type ILIKE '%FEE%'
  AND amount_usd IS NOT NULL
GROUP BY account_id
ORDER BY fee_usd DESC;`
- **openai/gpt-oss-20b / fees_total**: expected 1386.736314, got '$-1,386.74'  
  SQL: `SELECT SUM(signed_amount_usd) AS total_fees_usd FROM v_transactions WHERE date BETWEEN DATE '2026-01-01' AND DATE '2026-12-31' AND type='FEE' AND signed_amount_usd IS NOT NULL;`
- **openai/gpt-oss-20b / unrealized_nov**: status error: BadRequestError: Error code: 400 - Parsing failed. The model generated output that could not be parsed. Please adjust your prompt. See 'failed_generation' for more details.  
  SQL: ``
