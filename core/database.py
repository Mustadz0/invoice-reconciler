import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from .models import Invoice, BankTransaction, MatchResult

DB_PATH = Path(__file__).parent.parent / "data" / "reconciler.db"


def get_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _init(conn)
    return conn


def _init(conn: sqlite3.Connection):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,
            vendor_name TEXT DEFAULT '',
            invoice_number TEXT DEFAULT '',
            date TEXT,
            due_date TEXT,
            total_amount REAL DEFAULT 0,
            tax_amount REAL DEFAULT 0,
            subtotal REAL DEFAULT 0,
            currency TEXT DEFAULT 'USD',
            line_items TEXT DEFAULT '[]',
            raw_text TEXT DEFAULT '',
            parser_confidence REAL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS bank_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT DEFAULT '',
            date TEXT,
            description TEXT DEFAULT '',
            amount REAL DEFAULT 0,
            currency TEXT DEFAULT 'USD',
            reference TEXT DEFAULT '',
            raw_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS match_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            bank_tx_id INTEGER,
            invoice_amount REAL DEFAULT 0,
            bank_amount REAL,
            confidence REAL DEFAULT 0,
            method TEXT DEFAULT 'fuzzy',
            status TEXT DEFAULT 'unmatched',
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (invoice_id) REFERENCES invoices(id),
            FOREIGN KEY (bank_tx_id) REFERENCES bank_transactions(id)
        );
        CREATE TABLE IF NOT EXISTS reconciliation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT DEFAULT '',
            total_invoices INTEGER DEFAULT 0,
            total_bank_tx INTEGER DEFAULT 0,
            matched_count INTEGER DEFAULT 0,
            unmatched_count INTEGER DEFAULT 0,
            discrepancy_count INTEGER DEFAULT 0,
            total_match REAL DEFAULT 0,
            total_unmatched REAL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        );
    """)


class ReconDB:
    def __init__(self):
        self.conn = get_db()

    # -- Invoices --
    def add_invoice(self, inv: Invoice) -> int:
        cur = self.conn.execute(
            """INSERT INTO invoices (filename, vendor_name, invoice_number, date, due_date,
               total_amount, tax_amount, subtotal, currency, line_items, raw_text, parser_confidence)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (inv.filename, inv.vendor_name, inv.invoice_number, inv.date, inv.due_date,
             float(inv.total_amount), float(inv.tax_amount), float(inv.subtotal),
             inv.currency, str(inv.line_items), inv.raw_text[:5000], inv.parser_confidence),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_invoices(self) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM invoices ORDER BY created_at DESC"
        ).fetchall()

    def get_invoice(self, pid: int) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM invoices WHERE id = ?", (pid,)
        ).fetchone()

    def delete_invoice(self, pid: int):
        self.conn.execute("DELETE FROM match_results WHERE invoice_id = ?", (pid,))
        self.conn.execute("DELETE FROM invoices WHERE id = ?", (pid,))
        self.conn.commit()

    # -- Bank Transactions --
    def add_bank_tx(self, tx: BankTransaction) -> int:
        cur = self.conn.execute(
            """INSERT INTO bank_transactions (batch_id, date, description, amount, currency, reference, raw_json)
               VALUES (?,?,?,?,?,?,?)""",
            (tx.reference[:20], tx.date, tx.description, float(tx.amount), tx.currency, tx.reference, str(tx.raw)),
        )
        self.conn.commit()
        return cur.lastrowid

    def add_bank_txs_batch(self, txs: List[BankTransaction], batch_id: str = ""):
        for tx in txs:
            tx.reference = batch_id
            self.add_bank_tx(tx)

    def get_bank_txs(self) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM bank_transactions ORDER BY date DESC"
        ).fetchall()

    def delete_bank_txs(self, batch_id: str = ""):
        if batch_id:
            self.conn.execute("DELETE FROM bank_transactions WHERE batch_id = ?", (batch_id,))
        else:
            self.conn.execute("DELETE FROM bank_transactions")
        self.conn.commit()

    # -- Matching --
    def save_match(self, m: MatchResult) -> int:
        cur = self.conn.execute(
            """INSERT INTO match_results (invoice_id, bank_tx_id, invoice_amount, bank_amount, confidence, method, status, notes)
               VALUES (?,?,?,?,?,?,?,?)""",
            (m.invoice_id, m.bank_tx_id, float(m.invoice_amount),
             float(m.bank_amount) if m.bank_amount else None,
             m.confidence, m.method, m.status, m.notes),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_matches(self) -> List[sqlite3.Row]:
        return self.conn.execute(
            """SELECT m.*, i.vendor_name, i.invoice_number, i.date as inv_date,
                      i.total_amount as inv_total, b.date as tx_date, b.description as tx_desc,
                      b.amount as tx_amount
               FROM match_results m
               LEFT JOIN invoices i ON m.invoice_id = i.id
               LEFT JOIN bank_transactions b ON m.bank_tx_id = b.id
               ORDER BY m.created_at DESC"""
        ).fetchall()

    def get_matches_for_invoice(self, inv_id: int) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM match_results WHERE invoice_id = ? ORDER BY confidence DESC",
            (inv_id,),
        ).fetchall()

    # -- Reconciliation Runs --
    def save_run(self, name: str, total_inv: int, total_bank: int,
                 matched: int, unmatched: int, discrep: int,
                 match_amt: float, unmatch_amt: float) -> int:
        cur = self.conn.execute(
            """INSERT INTO reconciliation_runs (name, total_invoices, total_bank_tx,
               matched_count, unmatched_count, discrepancy_count,
               total_match, total_unmatched)
               VALUES (?,?,?,?,?,?,?,?)""",
            (name, total_inv, total_bank, matched, unmatched, discrep, match_amt, unmatch_amt),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_runs(self, limit: int = 10) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM reconciliation_runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def close(self):
        self.conn.close()
