"""Ask My Portfolio agent.

The model never sees result rows. It either writes one SELECT (plus a one-line explanation
of the method) or refuses. Code validates the SQL, runs it, and builds the answer from the
rows, so every number in the answer comes straight from DuckDB.

Usage: python agent.py "What was the total market value of all accounts on 2026-09-30?"
"""
import json
import re
import sys
from datetime import date
from decimal import Decimal

import db
import llm

MAX_ATTEMPTS = 3          # first try + retries after a SQL error
MAX_ROWS = 200            # rows returned to the caller / web app
ALLOWED_RELATIONS = set(db.VIEWS)
ALLOWED_FUNCTIONS = {"modified_dietz"}
RAW_TABLES = set(db.TABLES)

VIEW_NOTES = {
    "v_prices": "daily close per security, in its own currency and in USD (GB1 pence already fixed)",
    "v_transactions": "every transaction; amount / amount_usd are always positive (as on the statement); cash_change(_usd) is the "
                      "effect on cash (+ in / - out); units_change is + BUY / - SELL; amount_usd uses that day's FX "
                      "(NULL when no FX rate exists); is_external_flow = DEPOSIT/WITHDRAWAL",
    "v_daily_cash": "end-of-day cash per account per business day, local and USD",
    "v_daily_positions": "end-of-day units held per account and security (non-zero only), with asset_class and holding_value(_usd) = units x close",
    "v_daily_value": "end-of-day account value in USD: holdings_usd + cash_usd = total_value_usd",
    "v_realized_gains": "one row per SELL: average-cost realized gain; realized_gain_usd uses each BUY's and the SELL's own FX rate",
}

RULES = """\
Rules:
- Data covers business days 2026-01-02 to 2026-11-30 only. Base currency is USD. All values are end of day.
- Query only the views listed above and modified_dietz. One SELECT (or WITH ... SELECT) statement.
- Returns: always use modified_dietz(start_date, end_date). start_date is the close the period starts FROM,
  i.e. the last day of the previous period: Q3 2026 = modified_dietz(DATE '2026-06-30', DATE '2026-09-30').
  For a period starting before the data, use DATE '2026-01-02' (all accounts were empty then).
  Deposits and withdrawals are excluded by modified_dietz itself; do not subtract them again.
- Portfolio-level return across accounts = sum(gain_usd) / sum(denominator_usd) from modified_dietz.
- "Value", "worth" and "market value" of an account or the portfolio mean total_value_usd from v_daily_value
  (holdings + cash). Use holding_value_usd only when the question asks about holdings or specific securities.
- Equity share = equity holding_value_usd / total_value_usd on that date.
- Realized gains: sum realized_gain_usd from v_realized_gains.
- Fee T0127 is in CHF and has no FX rate (amount_usd is NULL); USD totals exclude it. Say so in the explanation.
- Name output columns by unit: money in USD ends with _usd, ratios end with _pct (return the ratio, e.g. 0.0176,
  not 1.76). Do not round. Include an identifying column (e.g. account_id) when returning several rows,
  and always include the value behind the answer (e.g. the return next to the best account).
- For "which ... highest / most / lowest" questions, sort so the answer is the first row.
- If the question names something ambiguous (e.g. "the bond fund" matches USBF and EUBF), return one row per match.
- If the data cannot answer the question (dates outside the coverage, missing fields), call cannot_answer.
- explanation: one line describing the method, filters and dates. Never state result numbers; you do not see them."""

TOOLS = [
    {"type": "function", "function": {
        "name": "run_query",
        "description": "Run one read-only DuckDB SELECT that answers the question.",
        "parameters": {"type": "object", "properties": {
            "sql": {"type": "string", "description": "A single SELECT statement."},
            "explanation": {"type": "string", "description": "One line on the method. No result numbers."},
        }, "required": ["sql", "explanation"]},
    }},
    {"type": "function", "function": {
        "name": "cannot_answer",
        "description": "Use when the data cannot answer the question.",
        "parameters": {"type": "object", "properties": {
            "reason": {"type": "string", "description": "One line on why, e.g. which data is missing."},
        }, "required": ["reason"]},
    }},
]


def connect():
    con = db.connect()
    con.execute("SET enable_external_access = false")  # no reading files from SQL
    con.execute("SET lock_configuration = true")       # and no turning it back on
    return con


def system_prompt(con) -> str:
    lines = ["You turn questions about an investment portfolio into one DuckDB SQL query.", "", "Views:"]
    for view in db.VIEWS:
        cols = ", ".join(f"{name} {kind}" for name, kind, *_ in con.execute(f"DESCRIBE {view}").fetchall())
        lines.append(f"- {view}({cols}): {VIEW_NOTES[view]}")
    lines += [
        "- modified_dietz(start_date, end_date) -> account_id, value_start, value_end, net_flows, weighted_flows, "
        "gain_usd, denominator_usd, return: Modified Dietz return per account in USD",
        "",
        "accounts: " + "; ".join(f"{a} = {o}, {t}, {c}" for a, o, t, c in con.execute("FROM accounts").fetchall()),
        "securities: " + "; ".join(f"{s} = {n} ({k}, {c})" for s, n, k, c in con.execute("FROM securities").fetchall()),
        "",
        RULES,
    ]
    return "\n".join(lines)


def validate(con, sql: str) -> str | None:
    """Return an error message if the SQL is not one SELECT over the allowed views, else None."""
    parsed = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if parsed.get("error"):
        return f"Not a single SELECT statement: {parsed.get('error_message')}"
    if len(parsed["statements"]) != 1:
        return "Send exactly one statement."
    tables, functions, ctes = [], [], set()
    _walk(parsed, tables, functions, ctes)
    if ctes & RAW_TABLES:
        return f"CTE names must not reuse raw table names: {sorted(ctes & RAW_TABLES)}"
    bad = [t for t in tables if t not in ALLOWED_RELATIONS | ctes]
    if bad:
        return f"Not allowed: {sorted(set(bad))}. Use only {sorted(ALLOWED_RELATIONS)}."
    bad = [f for f in functions if f not in ALLOWED_FUNCTIONS]
    if bad:
        return f"Table functions not allowed: {sorted(set(bad))}. Only modified_dietz."
    return None


def _walk(node, tables, functions, ctes):
    if isinstance(node, dict):
        if node.get("type") == "BASE_TABLE":
            name = node["table_name"].lower()
            tables.append(f"{node['schema_name']}.{name}" if node.get("schema_name") else name)
        elif node.get("type") == "TABLE_FUNCTION":
            functions.append(node["function"]["function_name"].lower())
        for entry in node.get("cte_map", {}).get("map", []):
            ctes.add(entry["key"].lower())
        for value in node.values():
            _walk(value, tables, functions, ctes)
    elif isinstance(node, list):
        for value in node:
            _walk(value, tables, functions, ctes)


def format_value(column: str, value) -> str:
    if value is None:
        return "n/a"
    if column.endswith("_usd"):
        return f"${value:,.2f}"
    if column.endswith("_pct"):
        return f"{value * 100:.2f}%"
    if isinstance(value, (Decimal, float)):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return str(value)


def format_answer(columns, rows) -> str:
    if len(rows) == 1 and len(columns) == 1:
        return format_value(columns[0], rows[0][0])
    if len(rows) == 1:
        return ", ".join(f"{c}: {format_value(c, v)}" for c, v in zip(columns, rows[0]))
    return "\n".join(" | ".join(format_value(c, v) for c, v in zip(columns, row)) for row in rows)


def _jsonable(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _stray_numbers(explanation: str, sql: str) -> list[str]:
    """Numbers in the explanation that are not dates, ids or already in the SQL."""
    text = re.sub(r"\d{4}-\d{2}-\d{2}|\b(?:Q[1-4]|ACC-\d+|T\d+|[A-Z]{2}\d)\b", "", explanation)
    return [n for n in re.findall(r"\d[\d,.]*", text) if n.strip(".,") not in sql]


def ask(question: str, model: str | None = None, con=None) -> dict:
    con = con or connect()
    messages = [{"role": "system", "content": system_prompt(con)}, {"role": "user", "content": question}]
    result = {"question": question, "model": model or llm.DEFAULT_MODEL, "status": "error",
              "answer": None, "explanation": None, "sql": None, "columns": [], "rows": [],
              "attempts": 0, "latency_s": 0.0, "waited_s": 0.0, "input_tokens": 0,
              "output_tokens": 0, "cost_usd": 0.0, "warnings": []}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        result["attempts"] = attempt
        try:
            reply = llm.chat(messages, tools=TOOLS, model=model, tool_choice="required")
        except llm.GenerationError:  # the provider could not parse the model's tool call
            error = "the model's tool call could not be parsed"
            result["warnings"].append(f"attempt {attempt}: {error}")
            messages = messages[:2] + [{"role": "user", "content":
                "Your previous tool call could not be parsed. Call run_query or cannot_answer again "
                "with valid JSON arguments."}]
            continue
        for key in ("latency_s", "waited_s", "input_tokens", "output_tokens"):
            result[key] += getattr(reply, key)
        result["cost_usd"] = None if reply.cost_usd is None or result["cost_usd"] is None \
            else result["cost_usd"] + reply.cost_usd

        calls = reply.message.tool_calls or []
        if not calls:
            result["answer"] = "The model did not return a query."
            return result
        call = calls[0]
        args = json.loads(call.function.arguments or "{}")

        if call.function.name == "cannot_answer":
            result.update(status="refused", answer="I can't answer that from this data.",
                          explanation=args.get("reason"))
            return result

        sql, explanation = args.get("sql", ""), args.get("explanation", "")
        result.update(sql=sql, explanation=explanation)
        error = validate(con, sql)
        if error is None:
            try:
                cursor = con.execute(sql)
                columns = [d[0] for d in cursor.description]
                rows = cursor.fetchall()
            except Exception as err:  # DuckDB error -> show the model the message, never rows
                error = str(err).splitlines()[0]
        if error is None:
            break
        messages.append({"role": "assistant", "content": reply.message.content or "",
                         "tool_calls": [c.model_dump() for c in calls]})
        messages.append({"role": "tool", "tool_call_id": call.id, "content": f"Query failed: {error}"})
    else:
        result["answer"] = f"The query failed after {MAX_ATTEMPTS} attempts: {error}"
        return result

    result["columns"] = columns
    result["rows"] = [[_jsonable(v) for v in row] for row in rows[:MAX_ROWS]]
    if len(rows) > MAX_ROWS:
        result["warnings"].append(f"showing {MAX_ROWS} of {len(rows)} rows")
    values = [v for row in rows for v in row if not isinstance(v, str)]  # ignore labels like account_id
    if not rows or (values and all(v is None for v in values)):
        result.update(status="refused", answer="The data doesn't cover this (the query returned no values).")
        return result
    if None in values:
        result["warnings"].append("some values are missing (NULL) in the result")
    stray = _stray_numbers(explanation, sql)
    if stray:
        result["warnings"].append(f"explanation mentions numbers not in the SQL: {stray}")
    result.update(status="answered", answer=format_answer(columns, rows))
    return result


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "What was the total market value of all accounts in USD on 2026-09-30?"
    r = ask(question)
    print(f"Q: {r['question']}\n\n{r['answer']}\n\nHow: {r['explanation']}\n")
    if r["sql"]:
        print(f"SQL:\n{r['sql']}\n")
    print(f"[{r['status']} | {r['model']} | {r['attempts']} attempt(s) | {r['latency_s']:.2f}s "
          f"+ {r['waited_s']:.1f}s waiting | {r['input_tokens']}+{r['output_tokens']} tokens | "
          f"${r['cost_usd'] or 0:.6f}]")
    for w in r["warnings"]:
        print("warning:", w)