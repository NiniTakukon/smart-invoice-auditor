from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .models import ROOT, InvoiceRecord, money


class Ledger:
    """每次操作使用独立连接。唯一键加事务避免并发写入重复报销。"""

    def __init__(self, path: str | Path = ROOT / "data/invoice_ledger.db"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS ledger (
                    invoice_number TEXT PRIMARY KEY NOT NULL,
                    invoice_date TEXT NOT NULL,
                    seller_name TEXT NOT NULL,
                    total_amount TEXT NOT NULL,
                    batch TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    file_name TEXT NOT NULL
                )
            """)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def find(self, number: str) -> dict | None:
        return self.lookup([number]).get(number)

    def lookup(self, numbers: Iterable[str]) -> dict[str, dict]:
        keys = sorted(set(numbers) - {""})
        results = {}
        with closing(self.connect()) as db:
            for i in range(0, len(keys), 500):
                chunk = keys[i:i + 500]
                sql = "SELECT * FROM ledger WHERE invoice_number IN (" + ",".join("?" * len(chunk)) + ")"
                for row in db.execute(sql, chunk):
                    results[row["invoice_number"]] = dict(row)
        return results

    def search(self, keyword: str = "", *, batch: str = "") -> list[dict]:
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute("""
                SELECT * FROM ledger
                WHERE (instr(invoice_number, ?) > 0 OR instr(seller_name, ?) > 0)
                  AND (? = '' OR batch = ?)
                ORDER BY imported_at DESC, rowid DESC
            """, (keyword, keyword, batch, batch))]

    def insert_many(self, records: Iterable[InvoiceRecord], batch: str,
                    *, imported_at: datetime | None = None) -> int:
        timestamp = (imported_at or datetime.now()).isoformat(timespec="seconds", sep=" ")
        rows = []
        for r in records:
            amount = money(r.total_amount)
            if not (r.invoice_number and r.invoice_date and r.seller_name and batch) or amount is None:
                raise ValueError("入库字段不完整")
            rows.append((r.invoice_number, r.invoice_date.isoformat(), r.seller_name,
                         str(amount), batch, timestamp, r.file_name))
        with closing(self.connect()) as db, db:
            db.executemany("INSERT INTO ledger VALUES(?,?,?,?,?,?,?)", rows)
        return len(rows)

    def delete(self, number: str) -> bool:
        with closing(self.connect()) as db, db:
            return db.execute("DELETE FROM ledger WHERE invoice_number = ?", (number,)).rowcount == 1

    def clear(self) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM ledger")
