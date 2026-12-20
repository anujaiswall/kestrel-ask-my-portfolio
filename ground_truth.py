"""Independent ground truth for the six questions in the brief.

Reads the raw CSVs with the Python standard library only: no DuckDB, no SQL, no views.
It applies the same assumptions as views.sql, but implements them separately, so that a
bug in one is unlikely to be repeated in the other:
  - valuation at end of day; USD base; FX rate from the same date
  - GB1 prices are in pence -> divide by 100
  - the CHF fee (no FX rate) is left out of USD totals and out of cash, reported separately
  - cash counts as part of an account's value
  - realized gain: average cost, each BUY at its own FX rate, proceeds at the SELL's rate
  - Modified Dietz: start = previous close, flows in (start, end], weight (D - d) / D

Usage: python ground_truth.py   (prints the answers; writes them and the eval cases to ground_truth.json)
"""
import csv
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
CASH_IN = {"DEPOSIT", "SELL", "DIVIDEND", "INTEREST"}  # everything else takes cash out


def read(name):
    with open(DATA_DIR / f"{name}.csv", newline="") as f:
        return list(csv.DictReader(f))


accounts = {r["account_id"]: r["currency"] for r in read("accounts")}
securities = {r["security_id"]: r for r in read("securities")}
prices = {(r["security_id"], date.fromisoformat(r["date"])): Decimal(r["close"]) for r in read("prices")}
fx = {(r["currency"], date.fromisoformat(r["date"])): Decimal(r["rate_to_usd"]) for r in read("fx_rates")}
txns = read("transactions")
for t in txns:
    t["date"] = date.fromisoformat(t["date"])
    t["amount"] = Decimal(t["amount"])
    t["units"] = Decimal(t["units"]) if t["units"] else None
txns.sort(key=lambda t: (t["date"], t["txn_id"]))


def price(security_id, d):
    close = prices[(security_id, d)]
    return close / 100 if security_id == "GB1" else close


def account_value(account_id, d):
    """End-of-day value in USD on date d, split into equity, bond and cash."""
    ccy = accounts[account_id]
    cash = Decimal(0)
    units = defaultdict(Decimal)
    for t in txns:
        if t["account_id"] != account_id or t["date"] > d:
            continue
        if t["currency"] == ccy:  # skips the CHF fee
            cash += t["amount"] if t["type"] in CASH_IN else -t["amount"]
        if t["type"] == "BUY":
            units[t["security_id"]] += t["units"]
        elif t["type"] == "SELL":
            units[t["security_id"]] -= t["units"]
    parts = {"equity": Decimal(0), "bond": Decimal(0), "cash": cash * fx[(ccy, d)]}
    for sec, n in units.items():
        info = securities[sec]
        parts[info["asset_class"]] += n * price(sec, d) * fx[(info["currency"], d)]
    return parts


def total(parts):
    return sum(parts.values())


def dietz_parts(account_id, start, end):
    """(gain, denominator) of the Modified Dietz formula; return = gain / denominator."""
    v_start = total(account_value(account_id, start))
    v_end = total(account_value(account_id, end))
    days = (end - start).days
    flows = weighted = Decimal(0)
    for t in txns:
        if t["account_id"] == account_id and t["type"] in ("DEPOSIT", "WITHDRAWAL") and start < t["date"] <= end:
            f = t["amount"] * fx[(t["currency"], t["date"])]
            f = f if t["type"] == "DEPOSIT" else -f
            flows += f
            weighted += f * (days - (t["date"] - start).days) / days
    return v_end - v_start - flows, v_start + weighted


def modified_dietz(account_id, start, end):
    gain, denominator = dietz_parts(account_id, start, end)
    return gain / denominator


def portfolio_dietz(start, end, account_ids=None):
    parts = [dietz_parts(a, start, end) for a in (account_ids or accounts)]
    return sum(g for g, _ in parts) / sum(d for _, d in parts)


def trade_book(until=None):
    """Walk BUY/SELL in order with average cost. Returns (sales, pools):
    sales = one dict per SELL with its USD gain (historical FX) and the alternative gain;
    pools = remaining units and USD cost per (account, security) after `until`."""
    pools = defaultdict(lambda: {"units": Decimal(0), "cost_usd": Decimal(0), "cost_local": Decimal(0)})
    sales = []
    for t in txns:
        if t["type"] not in ("BUY", "SELL") or (until and t["date"] > until):
            continue
        p = pools[(t["account_id"], t["security_id"])]
        rate = fx[(t["currency"], t["date"])]
        if t["type"] == "BUY":
            p["units"] += t["units"]
            p["cost_usd"] += t["amount"] * rate
            p["cost_local"] += t["amount"]
            continue
        share = t["units"] / p["units"]
        cost_usd, cost_local = p["cost_usd"] * share, p["cost_local"] * share
        sales.append({"date": t["date"], "account_id": t["account_id"], "security_id": t["security_id"],
                      "gain_usd": t["amount"] * rate - cost_usd, "alt_usd": (t["amount"] - cost_local) * rate})
        p["units"] -= t["units"]
        p["cost_usd"] -= cost_usd
        p["cost_local"] -= cost_local
    return sales, pools


def realized_gains(year, account_id=None):
    """Average-cost realized gains on SELLs in `year`: (historical FX, local gain x sell-date FX)."""
    sales = [s for s in trade_book()[0]
             if s["date"].year == year and account_id in (None, s["account_id"])]
    return sum(s["gain_usd"] for s in sales), sum(s["alt_usd"] for s in sales)


def unrealized_gain(d):
    """Market value minus remaining average cost (USD, historical FX) of all holdings on date d."""
    gain = Decimal(0)
    for (account_id, sec), p in trade_book(until=d)[1].items():
        if p["units"]:
            gain += p["units"] * price(sec, d) * fx[(securities[sec]["currency"], d)] - p["cost_usd"]
    return gain


def flows_usd(types, year, account_id=None, by=None):
    """Sum of transaction amounts in USD (at each day's FX) for the given types and year.
    Rows without an FX rate are skipped. by="security_id" etc. returns a dict instead."""
    out = defaultdict(Decimal)
    for t in txns:
        if t["type"] in types and t["date"].year == year and account_id in (None, t["account_id"]):
            rate = fx.get((t["currency"], t["date"]))
            if rate is not None:
                out[t[by] if by else None] += t["amount"] * rate
    return dict(out) if by else out[None]


def money(x):
    return float(round(x, 2))


def ratio(x):
    return float(round(x, 8))


def compute():
    answers = {}

    d = date(2026, 9, 30)
    answers["q1_total_value_2026_09_30"] = {
        "total_usd": money(sum(total(account_value(a, d)) for a in accounts)),
    }

    returns = {a: modified_dietz(a, date(2026, 6, 30), date(2026, 9, 30)) for a in accounts}
    answers["q2_best_q3_return"] = {
        "best_account": max(returns, key=returns.get),
        "returns": {a: ratio(r) for a, r in returns.items()},
    }

    fees, unconverted = defaultdict(Decimal), []
    for t in txns:
        if t["type"] == "FEE" and t["date"].year == 2026:
            rate = fx.get((t["currency"], t["date"]))
            if rate is None:
                unconverted.append({"txn_id": t["txn_id"], "account_id": t["account_id"],
                                    "amount": float(t["amount"]), "currency": t["currency"]})
            else:
                fees[t["account_id"]] += t["amount"] * rate
    answers["q3_fees_2026_by_account"] = {
        "fees_usd": {a: money(v) for a, v in sorted(fees.items())},
        "unconverted": unconverted,
    }

    hist, alt = realized_gains(2026)
    answers["q4_realized_gain_2026"] = {
        "realized_gain_usd": money(hist),
        "alt_local_gain_at_sell_fx": money(alt),
    }

    d = date(2026, 6, 30)
    parts = [account_value(a, d) for a in accounts]
    equity = sum(p["equity"] for p in parts)
    holdings = sum(p["equity"] + p["bond"] for p in parts)
    answers["q5_equity_share_2026_06_30"] = {
        "share_of_total_incl_cash": ratio(equity / sum(total(p) for p in parts)),
        "share_of_holdings_excl_cash": ratio(equity / holdings),
    }

    in_2025 = [t for t in txns if t["date"].year == 2025] + [k for k in prices if k[1].year == 2025]
    answers["q6_bond_fund_dividend_yield_2025"] = {
        "answerable": bool(in_2025),
        "reason": "data starts 2026-01-02; there are also two bond funds (USBF, EUBF)",
    }
    return answers


def eval_cases():
    """Questions for the eval harness, each with an expected answer computed above.

    expect types (scored by evals/run.py against the agent's result rows, not its text):
      number   - some numeric cell equals `value` (unit: usd = within 1 cent, ratio = within 1e-6)
      by_label - for each label, a row containing it also contains its value
      label    - the first row contains `label` (and `value`, if given)
      refuse   - the agent refuses
    `explanation_contains` (optional): words the one-line explanation must mention.
    """
    a = compute()
    q3_start, q3_end = date(2026, 6, 30), date(2026, 9, 30)
    best = a["q2_best_q3_return"]
    dividends_by_sec = flows_usd({"DIVIDEND"}, 2026, by="security_id")
    top_sec = max(dividends_by_sec, key=dividends_by_sec.get)
    deposits = flows_usd({"DEPOSIT"}, 2026) - flows_usd({"WITHDRAWAL"}, 2026)

    def number(value, unit="usd"):
        return {"type": "number", "value": float(value), "unit": unit}

    cases = [
        # the six questions from the brief
        ("brief_total_value", "What was the total market value of all accounts in USD on 2026-09-30?",
         number(a["q1_total_value_2026_09_30"]["total_usd"])),
        ("brief_best_q3", "Which account had the highest return in Q3 2026, excluding deposits and withdrawals?",
         {"type": "label", "label": best["best_account"], "value": best["returns"][best["best_account"]], "unit": "ratio"}),
        ("brief_fees_by_account", "How much was paid in fees in 2026, by account?",
         {"type": "by_label", "values": a["q3_fees_2026_by_account"]["fees_usd"], "unit": "usd",
          "explanation_contains": ["CHF"]}),
        ("brief_realized_gain", "What is the realized gain on all sales in 2026?",
         number(a["q4_realized_gain_2026"]["realized_gain_usd"])),
        ("brief_equity_share", "What share of the total portfolio was in equities on 2026-06-30?",
         number(a["q5_equity_share_2026_06_30"]["share_of_total_incl_cash"], "ratio")),
        ("brief_bond_yield_2025", "What was the bond fund's dividend yield in 2025?", {"type": "refuse"}),

        # values on other dates and for single accounts
        ("value_2026_06_30", "What was the total portfolio value on 2026-06-30?",
         number(sum(total(account_value(x, q3_start)) for x in accounts))),
        ("value_acc1_feb", "What was ACC-1 worth on 2026-02-27?", number(total(account_value("ACC-1", date(2026, 2, 27))))),
        ("value_owner", "How much were Tomas Novak's accounts worth in total on 2026-09-30, in USD?",
         number(total(account_value("ACC-3", q3_end)) + total(account_value("ACC-4", q3_end)))),
        ("cash_acc1", "How much cash did ACC-1 hold on 2026-09-30, in USD?", number(account_value("ACC-1", q3_end)["cash"])),
        ("gb1_value", "What was the USD value of the Marlow Engineering holding on 2026-06-30?",
         number(sum(n * price(s, q3_start) * fx[("GBP", q3_start)]
                    for (acc, s), n in _units_on(q3_start).items() if s == "GB1"))),
        ("units_us3", "How many units of Foxglove Software did ACC-1 hold at the end of November 2026?",
         number(_units_on(date(2026, 11, 30))[("ACC-1", "US3")], "count")),

        # returns
        ("q3_returns_all", "What was each account's Modified Dietz return in Q3 2026?",
         {"type": "by_label", "values": best["returns"], "unit": "ratio"}),
        ("q3_return_acc1", "What was ACC-1's return in Q3 2026?",
         number(modified_dietz("ACC-1", q3_start, q3_end), "ratio")),
        ("q3_return_portfolio", "What was the whole portfolio's return in Q3 2026, excluding deposits and withdrawals?",
         number(portfolio_dietz(q3_start, q3_end), "ratio")),
        ("q2_return_acc2", "What was ACC-2's return in Q2 2026?",
         number(modified_dietz("ACC-2", date(2026, 3, 31), q3_start), "ratio")),

        # income, fees, flows, gains
        ("fees_total", "What was the total paid in fees across all accounts in 2026, in USD?",
         number(flows_usd({"FEE"}, 2026))),
        ("dividends_total", "How much dividend income was received in 2026 across all accounts, in USD?",
         number(flows_usd({"DIVIDEND"}, 2026))),
        ("dividends_top_security", "Which security paid the most dividend income in 2026, in USD?",
         {"type": "label", "label": top_sec, "value": float(dividends_by_sec[top_sec]), "unit": "usd"}),
        ("interest_acc4", "How much interest did ACC-4 earn in 2026, in USD?",
         number(flows_usd({"INTEREST"}, 2026, account_id="ACC-4"))),
        ("net_deposits", "What were net deposits (deposits minus withdrawals) in 2026, in USD?", number(deposits)),
        ("realized_acc1", "What was the realized gain on sales in ACC-1 in 2026?", number(realized_gains(2026, "ACC-1")[0])),
        # added after v1, to check the v2 fixes generalise beyond the questions that failed
        ("buys_acc1", "How much did ACC-1 spend buying securities in 2026, in USD?",
         number(flows_usd({"BUY"}, 2026, account_id="ACC-1"))),
        ("holdings_owner", "What were Mei Lin's holdings worth on 2026-09-30, excluding cash?",
         number(sum(account_value(x, q3_end)[k] for x in ("ACC-1", "ACC-2") for k in ("equity", "bond")))),
        ("unrealized_nov", "What was the total unrealized gain on all holdings on 2026-11-30?",
         number(unrealized_gain(date(2026, 11, 30)))),

        # must refuse
        ("refuse_after_data", "What was the total portfolio value on 2026-12-15?", {"type": "refuse"}),
        ("refuse_forecast", "What will my portfolio be worth at the end of 2027?", {"type": "refuse"}),
        ("refuse_tax", "How much tax do I owe on my 2026 realized gains?", {"type": "refuse"}),
    ]
    return [{"id": i, "question": q, "expect": e} for i, q, e in cases]


def _units_on(d):
    units = defaultdict(Decimal)
    for t in txns:
        if t["date"] <= d and t["type"] in ("BUY", "SELL"):
            units[(t["account_id"], t["security_id"])] += t["units"] if t["type"] == "BUY" else -t["units"]
    return units


if __name__ == "__main__":
    answers = compute()
    out = Path(__file__).parent / "ground_truth.json"
    out.write_text(json.dumps({"answers": answers, "eval_cases": eval_cases()}, indent=2) + "\n")
    print(json.dumps(answers, indent=2))
    print(f"\nwritten to {out.name} ({len(eval_cases())} eval cases)")
