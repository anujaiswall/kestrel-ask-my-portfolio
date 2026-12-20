"""Compare the DuckDB views against the independent ground truth.

Usage: python check.py   (prints OK or MISMATCH per check; exits 1 on any mismatch)
"""
import sys

import db
import ground_truth

MONEY_TOL = 0.01    # one cent
RATIO_TOL = 1e-6

con = db.connect()
truth = ground_truth.compute()
failures = 0


def sql(query):
    return con.execute(query).fetchall()


def check(label, expected, actual, tol=None):
    global failures
    if tol is None:
        ok = expected == actual
    else:
        ok = actual is not None and abs(float(expected) - float(actual)) <= tol
    failures += not ok
    print(f"{'OK      ' if ok else 'MISMATCH'}  {label}: expected {expected}, views {actual}")


# Q1 total market value on 2026-09-30
q1 = truth["q1_total_value_2026_09_30"]
check("Q1 total value 2026-09-30", q1["total_usd"],
      sql("SELECT sum(total_value_usd) FROM v_daily_value WHERE date = DATE '2026-09-30'")[0][0], MONEY_TOL)

# Q2 Q3 Modified Dietz returns
q2 = truth["q2_best_q3_return"]
rows = dict(sql("SELECT account_id, return FROM modified_dietz(DATE '2026-06-30', DATE '2026-09-30')"))
for account, expected in q2["returns"].items():
    check(f"Q2 Q3 return {account}", expected, rows.get(account), RATIO_TOL)
check("Q2 best account", q2["best_account"], max(rows, key=rows.get))

# Q3 fees in 2026 by account
q3 = truth["q3_fees_2026_by_account"]
rows = dict(sql("""SELECT account_id, sum(amount_usd) FROM v_transactions
                   WHERE type = 'FEE' AND year(date) = 2026 AND amount_usd IS NOT NULL
                   GROUP BY account_id"""))
for account, expected in q3["fees_usd"].items():
    check(f"Q3 fees {account}", expected, rows.get(account), MONEY_TOL)
unconverted = [r[0] for r in sql("""SELECT txn_id FROM v_transactions
                                    WHERE type = 'FEE' AND year(date) = 2026 AND amount_usd IS NULL""")]
check("Q3 unconverted fees", [u["txn_id"] for u in q3["unconverted"]], unconverted)

# Q4 realized gain on 2026 sales
q4 = truth["q4_realized_gain_2026"]
hist, alt = sql("""SELECT sum(realized_gain_usd), sum(realized_gain_local * sell_rate_to_usd)
                   FROM v_realized_gains WHERE year(date) = 2026""")[0]
check("Q4 realized gain (historical FX)", q4["realized_gain_usd"], hist, MONEY_TOL)
check("Q4 realized gain (alt: local x sell FX)", q4["alt_local_gain_at_sell_fx"], alt, MONEY_TOL)

# Q5 equity share on 2026-06-30
q5 = truth["q5_equity_share_2026_06_30"]
equity, holdings = sql("""SELECT sum(holding_value_usd) FILTER (WHERE asset_class = 'equity'),
                                 sum(holding_value_usd)
                          FROM v_daily_positions WHERE date = DATE '2026-06-30'""")[0]
total = sql("SELECT sum(total_value_usd) FROM v_daily_value WHERE date = DATE '2026-06-30'")[0][0]
check("Q5 equity share incl. cash", q5["share_of_total_incl_cash"], equity / total, RATIO_TOL)
check("Q5 equity share excl. cash", q5["share_of_holdings_excl_cash"], equity / holdings, RATIO_TOL)

# Q6 bond fund dividend yield in 2025: must be unanswerable
q6 = truth["q6_bond_fund_dividend_yield_2025"]
rows_2025 = sql("""SELECT (SELECT count(*) FROM v_transactions WHERE year(date) = 2025)
                        + (SELECT count(*) FROM v_prices WHERE year(date) = 2025)""")[0][0]
check("Q6 answerable (2025 data present)", q6["answerable"], rows_2025 > 0)

print(f"\n{'all checks passed' if not failures else f'{failures} mismatch(es)'}")
sys.exit(1 if failures else 0)