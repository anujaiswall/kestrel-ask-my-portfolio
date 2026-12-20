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
--    signed_amount: effect on the account's cash (+ money in, - money out).
--    signed_units:  effect on the position (+ BUY, - SELL, NULL otherwise).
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
         ELSE -t.amount END AS signed_amount,
    CASE t.type WHEN 'BUY' THEN t.units WHEN 'SELL' THEN -t.units END AS signed_units,
    fx.rate_to_usd,
    t.amount * fx.rate_to_usd AS amount_usd,
    CASE WHEN t.type IN ('DEPOSIT', 'SELL', 'DIVIDEND', 'INTEREST') THEN t.amount
         ELSE -t.amount END * fx.rate_to_usd AS signed_amount_usd,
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
    SELECT t.account_id, t.date, sum(t.signed_amount) AS net_amount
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