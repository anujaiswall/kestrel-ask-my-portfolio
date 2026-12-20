"""Load the Kestrel CSVs into an in-memory DuckDB database.

The raw CSVs are loaded unchanged; data fixes (e.g. GB1 pence) live in views defined in views.sql.
"""
import os
from pathlib import Path

import duckdb

DATA_DIR = Path(os.environ.get("KESTREL_DATA_DIR", Path(__file__).parent / "data"))
VIEWS_SQL = Path(__file__).parent / "views.sql"
VIEWS = ["v_prices", "v_transactions", "v_daily_cash","v_daily_positions", "v_daily_value","v_realized_gains"]

# Explicit column types so DuckDB never guesses (money as DECIMAL, not float).
TABLES = {
    "accounts": {
        "account_id": "VARCHAR", "owner": "VARCHAR",
        "account_type": "VARCHAR", "currency": "VARCHAR",
    },
    "securities": {
        "security_id": "VARCHAR", "name": "VARCHAR",
        "asset_class": "VARCHAR", "currency": "VARCHAR",
    },
    "transactions": {
        "txn_id": "VARCHAR", "date": "DATE", "account_id": "VARCHAR",
        "type": "VARCHAR", "security_id": "VARCHAR", "units": "DECIMAL(18,4)",
        "amount": "DECIMAL(18,2)", "currency": "VARCHAR",
    },
    "prices": {"security_id": "VARCHAR", "date": "DATE", "close": "DECIMAL(18,4)"},
    "fx_rates": {"currency": "VARCHAR", "date": "DATE", "rate_to_usd": "DECIMAL(18,6)"},
}


def connect(data_dir: Path = DATA_DIR) -> duckdb.DuckDBPyConnection:
    """Return an in-memory connection with one table per CSV."""
    con = duckdb.connect()
    for name, columns in TABLES.items():
        path = data_dir / f"{name}.csv"
        con.execute(
            f"CREATE TABLE {name} AS SELECT * FROM read_csv(?, header = true, columns = ?)",
            [str(path), columns],
        )
    con.execute(VIEWS_SQL.read_text())
    return con
   


if __name__ == "__main__":
    con = connect()
    for name in [*TABLES, *VIEWS]:
        count = con.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        print(f"{name:<13} {count:>5} rows")
