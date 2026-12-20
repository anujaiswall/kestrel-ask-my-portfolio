-- Cleaned views on top of the raw CSV tables. The agent only sees these.
-- Conventions: valuation is end of day; USD is the base currency;
-- every rate is the fx_rates row for the same currency and date.

-- 1. Prices in the security's own currency, plus USD.
--    Data fix: GB1 is quoted in pence in prices.csv, so divide by 100 to get GBP
--    (T0046 bought GB1 at 13.54 GBP while the raw close was 1354).
CREATE OR REPLACE VIEW v_prices AS
SELECT
    p.security_id,
    p.date,
    s.currency,
    CASE WHEN p.security_id = 'GB1' THEN p.close * 0.01 ELSE p.close END AS close,
    fx.rate_to_usd,
    CASE WHEN p.security_id = 'GB1' THEN p.close * 0.01 ELSE p.close END
        * fx.rate_to_usd AS close_usd
FROM prices p
JOIN securities s USING (security_id)
JOIN fx_rates fx ON fx.currency = s.currency AND fx.date = p.date;


-- 2. Transactions with signs and USD values.
--    amount / amount_usd: always positive, as on the statement (use for "how much was paid / received").
--    cash_change(_usd): effect on the account's cash (+ money in, - money out); sum it for net cash movement.
--    units_change: effect on the position (+ BUY, - SELL, NULL otherwise).
--    amount_usd is NULL when there is no FX rate for the currency (the CHF fee T0127).
CREATE OR REPLACE VIEW v_transactions AS
SELECT
    t.txn_id,
    t.date,
    t.account_id,
    t.type,
    t.security_id,
    t.units,
    t.amount,
    t.currency,
    CASE WHEN t.type IN ('DEPOSIT', 'SELL', 'DIVIDEND', 'INTEREST') THEN t.amount
         ELSE -t.amount END AS cash_change,
    CASE t.type WHEN 'BUY' THEN t.units WHEN 'SELL' THEN -t.units END AS units_change,
    fx.rate_to_usd,
    t.amount * fx.rate_to_usd AS amount_usd,
    CASE WHEN t.type IN ('DEPOSIT', 'SELL', 'DIVIDEND', 'INTEREST') THEN t.amount
         ELSE -t.amount END * fx.rate_to_usd AS cash_change_usd,
    t.type IN ('DEPOSIT', 'WITHDRAWAL') AS is_external_flow
FROM transactions t
LEFT JOIN fx_rates fx ON fx.currency = t.currency AND fx.date = t.date;


-- 3. End-of-day cash per account for every business day in the data.
--    Cash is held in the account's currency. Transactions in another currency
--    (only the CHF fee T0127) are left out, because there is no rate to convert them.
CREATE OR REPLACE VIEW v_daily_cash AS
WITH calendar AS (
    SELECT DISTINCT date FROM fx_rates
),
daily_flows AS (
    SELECT t.account_id, t.date, sum(t.cash_change) AS net_amount
    FROM v_transactions t
    JOIN accounts a USING (account_id)
    WHERE t.currency = a.currency
    GROUP BY ALL
)
SELECT
    a.account_id,
    c.date,
    a.currency,
    sum(coalesce(f.net_amount, 0)) OVER (
        PARTITION BY a.account_id ORDER BY c.date
    ) AS cash,
    fx.rate_to_usd,
    sum(coalesce(f.net_amount, 0)) OVER (
        PARTITION BY a.account_id ORDER BY c.date
    ) * fx.rate_to_usd AS cash_usd
FROM accounts a
CROSS JOIN calendar c
LEFT JOIN daily_flows f ON f.account_id = a.account_id AND f.date = c.date
JOIN fx_rates fx ON fx.currency = a.currency AND fx.date = c.date;


-- 4. End-of-day units held per account and security, valued at that day's close.
--    Only days with a non-zero position are kept.
CREATE OR REPLACE VIEW v_daily_positions AS
WITH calendar AS (
    SELECT DISTINCT date FROM fx_rates
),
held AS (  -- every (account, security) pair that was ever traded
    SELECT DISTINCT account_id, security_id FROM v_transactions WHERE units_change IS NOT NULL
),
daily_trades AS (
    SELECT account_id, security_id, date, sum(units_change) AS net_units
    FROM v_transactions
    WHERE units_change IS NOT NULL
    GROUP BY ALL
),
running AS (
    SELECT
        h.account_id,
        h.security_id,
        c.date,
        sum(coalesce(d.net_units, 0)) OVER (
            PARTITION BY h.account_id, h.security_id ORDER BY c.date
        ) AS units
    FROM held h
    CROSS JOIN calendar c
    LEFT JOIN daily_trades d USING (account_id, security_id, date)
)
SELECT
    r.account_id,
    r.date,
    r.security_id,
    s.asset_class,
    p.currency,
    r.units,
    p.close,
    r.units * p.close AS holding_value,
    p.rate_to_usd,
    r.units * p.close_usd AS holding_value_usd
FROM running r
JOIN securities s USING (security_id)
JOIN v_prices p USING (security_id, date)
WHERE r.units <> 0;


-- 5. End-of-day total value per account in USD: holdings + cash.
CREATE OR REPLACE VIEW v_daily_value AS
WITH holdings AS (
    SELECT account_id, date, sum(holding_value_usd) AS holdings_usd
    FROM v_daily_positions
    GROUP BY ALL
)
SELECT
    c.account_id,
    c.date,
    coalesce(h.holdings_usd, 0) AS holdings_usd,
    c.cash_usd,
    coalesce(h.holdings_usd, 0) + c.cash_usd AS total_value_usd
FROM v_daily_cash c
LEFT JOIN holdings h USING (account_id, date);


-- 6. Realized gain on each SELL, using average cost.
--    Costs are tracked in USD at each BUY's own FX rate; proceeds use the SELL date's rate,
--    so realized_gain_usd includes currency gains. realized_gain_local is the same
--    calculation in the security's currency, with no FX.
--    Average cost: a BUY adds its cost to the pool; a SELL removes
--    (units sold / units held) of the pool. Walked trade by trade with a recursive CTE,
--    so it stays correct if an account buys again after selling.
CREATE OR REPLACE VIEW v_realized_gains AS
WITH RECURSIVE trades AS (
    SELECT
        account_id, security_id, txn_id, date, type, units, amount, currency,
        rate_to_usd, amount_usd,
        row_number() OVER (PARTITION BY account_id, security_id ORDER BY date, txn_id) AS n
    FROM v_transactions
    WHERE type IN ('BUY', 'SELL')
),
book AS (
    -- first trade in each pair: a BUY opens the cost pool
    SELECT
        t.*,
        t.units AS units_after,
        CAST(t.amount AS DECIMAL(38, 10)) AS cost_local_after,
        CAST(t.amount_usd AS DECIMAL(38, 10)) AS cost_usd_after,
        CAST(NULL AS DECIMAL(38, 10)) AS cost_local_sold,
        CAST(NULL AS DECIMAL(38, 10)) AS cost_usd_sold
    FROM trades t
    WHERE t.n = 1
       UNION ALL
    SELECT
        t.*,
        CASE WHEN t.type = 'BUY' THEN b.units_after + t.units
             WHEN t.units > b.units_after
                 THEN error('SELL ' || t.txn_id || ' sells more units than held')
             ELSE b.units_after - t.units END,
        CASE t.type WHEN 'BUY' THEN b.cost_local_after + t.amount
             ELSE b.cost_local_after - CAST(b.cost_local_after * t.units / b.units_after AS DECIMAL(38, 10)) END,
        CASE t.type WHEN 'BUY' THEN b.cost_usd_after + t.amount_usd
             ELSE b.cost_usd_after - CAST(b.cost_usd_after * t.units / b.units_after AS DECIMAL(38, 10)) END,
        CASE WHEN t.type = 'SELL' THEN CAST(b.cost_local_after * t.units / b.units_after AS DECIMAL(38, 10)) END,
        CASE WHEN t.type = 'SELL' THEN CAST(b.cost_usd_after * t.units / b.units_after AS DECIMAL(38, 10)) END
    FROM book b
    JOIN trades t
      ON t.account_id = b.account_id AND t.security_id = b.security_id AND t.n = b.n + 1
)
SELECT
    txn_id,
    date,
    account_id,
    security_id,
    currency,
    units AS units_sold,
    amount AS proceeds_local,
    cost_local_sold,
    amount - cost_local_sold AS realized_gain_local,
    rate_to_usd AS sell_rate_to_usd,
    amount_usd AS proceeds_usd,
    cost_usd_sold,
    amount_usd - cost_usd_sold AS realized_gain_usd
FROM book
WHERE type = 'SELL';


-- 7. Modified Dietz return per account between two valuation dates, in USD.
--    Usage: SELECT * FROM modified_dietz(DATE '2026-06-30', DATE '2026-09-30')
--    start_date is the close the period starts from (Q3 starts from the 2026-06-30 close).
--    Flows counted: DEPOSIT/WITHDRAWAL with start_date < date <= end_date, in USD at the
--    flow date's rate. Weight w = (D - d) / D with D = end_date - start_date and
--    d = flow date - start_date, i.e. a flow is treated as arriving at the end of its day.
--    Values use the latest close on or before each date; NULL if there is none.
--    Portfolio-level return = sum(gain_usd) / sum(denominator_usd).
CREATE OR REPLACE MACRO modified_dietz(start_date, end_date) AS TABLE
WITH v_start AS (
    SELECT account_id, total_value_usd AS value_start
    FROM v_daily_value
    WHERE date = (SELECT max(date) FROM v_daily_value WHERE date <= start_date)
),
v_end AS (
    SELECT account_id, total_value_usd AS value_end
    FROM v_daily_value
    WHERE date = (SELECT max(date) FROM v_daily_value WHERE date <= end_date)
),
flows AS (
    SELECT
        account_id,
        sum(cash_change_usd) AS net_flows,
        sum(cash_change_usd * (end_date - date) / (end_date - start_date)) AS weighted_flows
    FROM v_transactions
    WHERE is_external_flow AND date > start_date AND date <= end_date
    GROUP BY account_id
)
SELECT
    a.account_id,
    s.value_start,
    e.value_end,
    coalesce(f.net_flows, 0) AS net_flows,
    coalesce(f.weighted_flows, 0) AS weighted_flows,
    e.value_end - s.value_start - coalesce(f.net_flows, 0) AS gain_usd,
    s.value_start + coalesce(f.weighted_flows, 0) AS denominator_usd,
    (e.value_end - s.value_start - coalesce(f.net_flows, 0))
        / nullif(s.value_start + coalesce(f.weighted_flows, 0), 0) AS return
FROM accounts a
LEFT JOIN v_start s USING (account_id)
LEFT JOIN v_end e USING (account_id)
LEFT JOIN flows f USING (account_id);