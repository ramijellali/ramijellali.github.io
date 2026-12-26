"""Stand-ins for a CRM and an accounting system, plus a network that fails the way real ones do."""
from __future__ import annotations
import random, sqlite3


class Transient(Exception):
    """Timeout, 429 or 5xx. The call may or may not have been applied."""


class Permanent(Exception):
    """The system understood the call and refused it."""


class Crash(BaseException):
    """The worker process died."""


def _db(schema):
    db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(schema)
    return db


class CRM:
    """Like many CRMs: no idempotency keys, but records can be searched by an external reference."""

    def __init__(self):
        self.db = _db("""CREATE TABLE deals(id TEXT PRIMARY KEY, customer TEXT, amount_cents INT, stage TEXT, invoice_id TEXT, locked INT DEFAULT 0);
                         CREATE TABLE notes(n INTEGER PRIMARY KEY, deal_id TEXT, text TEXT, ref TEXT);""")

    def get_deal(self, deal_id):
        row = self.db.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
        if not row:
            raise Permanent(f"No deal {deal_id}")
        return dict(row)

    def update_deal(self, deal_id, stage, invoice_id):
        if self.get_deal(deal_id)["locked"]:
            raise Permanent("Deal is locked")
        self.db.execute("UPDATE deals SET stage=?, invoice_id=? WHERE id=?", (stage, invoice_id, deal_id))
        return {"ok": True}

    def add_note(self, deal_id, text, ref=""):
        return {"note": self.db.execute("INSERT INTO notes(deal_id,text,ref) VALUES(?,?,?)", (deal_id, text, ref)).lastrowid}

    def find_note(self, ref):
        row = self.db.execute("SELECT n FROM notes WHERE ref=?", (ref,)).fetchone()
        return {"note": row["n"]} if row else None

    def find_deal_by_invoice(self, invoice_id):
        row = self.db.execute("SELECT * FROM deals WHERE invoice_id=?", (invoice_id,)).fetchone()
        return dict(row) if row else None


class Finance:
    """Like many payment and accounting APIs: a create call can carry an idempotency key."""

    def __init__(self):
        self.db = _db("""CREATE TABLE invoices(id INTEGER PRIMARY KEY, customer TEXT, amount_cents INT, deal_id TEXT, status TEXT DEFAULT 'open', key TEXT UNIQUE);
                         CREATE TABLE payments(id TEXT PRIMARY KEY, customer TEXT, amount_cents INT, invoice_id INT);""")

    def create_invoice(self, customer, amount_cents, deal_id, key=None):
        if key:
            row = self.db.execute("SELECT id FROM invoices WHERE key=?", (key,)).fetchone()
            if row:
                return {"invoice_id": row["id"]}
        cur = self.db.execute("INSERT INTO invoices(customer,amount_cents,deal_id,key) VALUES(?,?,?,?)", (customer, amount_cents, deal_id, key))
        return {"invoice_id": cur.lastrowid}

    def void_invoice(self, invoice_id):
        self.db.execute("UPDATE invoices SET status='void' WHERE id=? AND status='open'", (invoice_id,))
        return {"ok": True}

    def get_payment(self, payment_id):
        row = self.db.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        if not row:
            raise Permanent(f"No payment {payment_id}")
        return dict(row)

    def open_invoices(self, customer, amount_cents):
        q = "SELECT id FROM invoices WHERE customer=? AND amount_cents=? AND status='open'"
        return [r["id"] for r in self.db.execute(q, (customer, amount_cents))]

    def apply_payment(self, payment_id, invoice_id):
        done = self.get_payment(payment_id)["invoice_id"]
        if done not in (None, invoice_id):
            raise Permanent("Payment is already applied to another invoice")
        self.db.execute("UPDATE payments SET invoice_id=? WHERE id=?", (invoice_id, payment_id))
        self.db.execute("UPDATE invoices SET status='paid' WHERE id=?", (invoice_id,))
        return {"ok": True}


class Flaky:
    """Wraps a system. Requests get lost, replies get lost, and now and then the worker dies."""

    def __init__(self, target, rng: random.Random, lost_request=0.0, lost_reply=0.0, crash=0.0):
        self.target, self.rng, self.p = target, rng, (lost_request, lost_reply, crash)

    def __getattr__(self, name):
        fn = getattr(self.target, name)

        def call(*args, **kwargs):
            lost_request, lost_reply, crash = self.p
            if self.rng.random() < lost_request:
                raise Transient("request timed out")
            result = fn(*args, **kwargs)
            if self.rng.random() < crash:
                raise Crash()
            if self.rng.random() < lost_reply:
                raise Transient("reply timed out")
            return result
        return call
