"""Host-only final step. Never expose browser writes to the comparison MCP.

A platform adapter must pin the official checkout document and implement a
single compare-and-submit operation. There is intentionally no pay operation.
"""

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import re
import sqlite3
import time
from typing import Protocol

from .compare import verify_handoff


@dataclass(frozen=True)
class Checkout:
    preview: dict
    document: str  # opaque tab + checkout nonce (not a URL or an address)
    separate_payment: bool  # positive platform evidence, not absence of a password box
    line_count: int


@dataclass(frozen=True)
class Receipt:
    document: str
    order_id: str
    sku: str
    quantity: int
    total_fen: int
    status: str


class Platform(Protocol):
    def checkout(self) -> Checkout: ...

    def submit_if_unchanged(self, expected: Checkout) -> Receipt | None:
        """Recheck the same document, cart, amount, address and pay mode at click time.

        Click ONLY a separate create-order control, once. Read the resulting
        order receipt from the official page; a redirect to a cashier is not proof.
        """
        ...


BLOCKED = "未提交：没有核实到可单独下单的结算页。"
UNKNOWN = "提交结果未确认，请查看我的订单，不要重复下单。"
DONE = "已下单，待付款。"


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _selection(request, selected, checkout, now):
    if (not isinstance(checkout, Checkout) or not checkout.document
            or checkout.separate_payment is not True or type(checkout.line_count) is not int
            or checkout.line_count != 1 or not isinstance(checkout.preview, dict)):
        return None
    result = verify_handoff(request, selected, checkout.preview, now=now)
    if result["status"] != "prepared" or not result["total_fen"]:
        return None
    # Pin all order fields, including the selected offer and applied discounts.
    # A fresh read may differ only in its observation timestamp.
    material = {k: v for k, v in checkout.preview.items() if k != "observed_at"}
    return _digest([request, selected, checkout.document, material])


class UnpaidOrders:
    """Persistent one-shot dispatch per trusted purchase ID; no automatic retries."""

    def __init__(self, db, clock=time.time):
        self.db, self.clock = db, clock
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS unpaid_orders(
                job TEXT PRIMARY KEY, scope TEXT NOT NULL, digest TEXT NOT NULL,
                created INTEGER NOT NULL, state TEXT NOT NULL)""")

    def submit_once(self, job, scope, request, selected, platform):
        """Called only for an explicit, host-authorized purchase, never a quotation."""
        if not job or not scope:
            return BLOCKED
        with closing(sqlite3.connect(self.db)) as con:
            prior = con.execute("SELECT scope,state FROM unpaid_orders WHERE job=?", (job,)).fetchone()
        if prior:
            return DONE if prior == (scope, "pending_payment") else UNKNOWN
        if platform is None:
            return BLOCKED
        now = int(self.clock())
        page = platform.checkout()
        digest = _selection(request, selected, page, now)
        if not digest:
            return BLOCKED
        with closing(sqlite3.connect(self.db)) as con, con:
            if not con.execute("INSERT OR IGNORE INTO unpaid_orders VALUES (?,?,?,?,'attempted')",
                               (job, scope, digest, now)).rowcount:
                saved = con.execute("SELECT scope,digest,state FROM unpaid_orders WHERE job=?", (job,)).fetchone()
                return DONE if saved == (scope, digest, "pending_payment") else UNKNOWN
        # Commit before any external write. A crash, timeout or lost reply must
        # leave 'attempted' durable; never infer that no order was created.
        try:
            receipt = platform.submit_if_unchanged(page)
        except Exception:
            return UNKNOWN
        if (not isinstance(receipt, Receipt) or receipt.document != page.document
                or receipt.status != "pending_payment"
                or not isinstance(receipt.order_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{5,64}", receipt.order_id)
                or receipt.sku != selected["sku"] or receipt.quantity != request["quantity"]
                or receipt.total_fen != page.preview["total_fen"]):
            return UNKNOWN
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE unpaid_orders SET state='pending_payment' WHERE job=?", (job,))
        return DONE
