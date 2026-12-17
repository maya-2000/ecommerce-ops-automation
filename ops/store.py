"""
The mock store: a stand-in for a Shopify-style storefront API.

Why a mock instead of a real Shopify dev store? To test reliability we must be
able to CAUSE failures on demand: outages, rate limits (HTTP 429), items that
keep failing. This mock has a "chaos switch" that does exactly that.
Field names follow Shopify's product/order style so it reads realistically.

The store data lives in data/store.db. Two things live outside the store,
like they do in real operations teams:
  data/warehouse/<client>.csv   the warehouse stock sheet (source of truth for stock)
  data/promos/<client>.csv      the promotion planning sheet
"""
import csv
import os
import random
import sqlite3
from dataclasses import dataclass, field

from ops.db import DATA_DIR, now_iso

STORE_DB = os.path.join(DATA_DIR, "store.db")


class RateLimited(Exception):
    """The store said 'too many requests, slow down' (HTTP 429)."""


class StoreUnavailable(Exception):
    """The store is down or timed out (HTTP 5xx)."""


@dataclass
class Chaos:
    """Failure injection settings. All zero = a healthy store."""
    rate_limit_rate: float = 0.0     # share of calls that get a 429
    outage_rate: float = 0.0         # share of calls that get a temporary 5xx
    down_ids: set = field(default_factory=set)  # these items fail every time (a lasting outage)
    seed: int = 7

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.calls = 0

    def maybe_fail(self, entity_id=None):
        self.calls += 1
        if entity_id in self.down_ids:
            raise StoreUnavailable(f"store unavailable for {entity_id}")
        r = self.rng.random()
        if r < self.rate_limit_rate:
            raise RateLimited("429 too many requests")
        if r < self.rate_limit_rate + self.outage_rate:
            raise StoreUnavailable("503 service unavailable")


class StoreClient:
    """Talks to ONE client's store. Every query is filtered by client_id,
    so this object physically cannot return another client's data."""

    def __init__(self, client_id, chaos=None, db_path=None):
        self.client_id = client_id
        self.chaos = chaos or Chaos()
        self.conn = sqlite3.connect(db_path or STORE_DB)
        self.conn.row_factory = sqlite3.Row

    def _rows(self, sql, *args):
        return [dict(r) for r in self.conn.execute(sql, (self.client_id, *args))]

    # ---- products ----
    def list_products(self):
        self.chaos.maybe_fail()
        return self._rows("SELECT * FROM products WHERE client_id=? ORDER BY id")

    def get_product(self, product_id):
        self.chaos.maybe_fail(product_id)
        rows = self._rows("SELECT * FROM products WHERE client_id=? AND id=?", product_id)
        return rows[0] if rows else None

    def update_product(self, product_id, field_name, value):
        """Only ever called after a human approved the change (see ops/approvals.py)."""
        assert field_name in {"title", "category", "price", "weight_g", "image_url"}
        self.chaos.maybe_fail(product_id)
        self.conn.execute(
            f"UPDATE products SET {field_name}=?, version=version+1, updated_at=? WHERE client_id=? AND id=?",
            (value, now_iso(), self.client_id, product_id))
        self.conn.commit()

    # ---- inventory ----
    def get_inventory(self, sku):
        self.chaos.maybe_fail(sku)
        rows = self._rows("SELECT * FROM inventory WHERE client_id=? AND sku=?", sku)
        return rows[0] if rows else None

    def set_inventory(self, sku, qty):
        self.chaos.maybe_fail(sku)
        self.conn.execute("UPDATE inventory SET qty=?, updated_at=? WHERE client_id=? AND sku=?",
                          (qty, now_iso(), self.client_id, sku))
        self.conn.commit()

    # ---- orders ----
    def list_orders(self):
        self.chaos.maybe_fail()
        return self._rows("SELECT * FROM orders WHERE client_id=? ORDER BY id")

    def get_order(self, order_id):
        self.chaos.maybe_fail(order_id)
        rows = self._rows("SELECT * FROM orders WHERE client_id=? AND id=?", order_id)
        return rows[0] if rows else None


def read_warehouse_sheet(client_id):
    """The warehouse team's stock sheet. Each row carries the time the sheet was exported."""
    with open(os.path.join(DATA_DIR, "warehouse", f"{client_id}.csv"), newline="") as f:
        return [dict(r, client_id=client_id) for r in csv.DictReader(f)]


def read_promo_plan(client_id):
    """The marketing team's planned promotions, before launch."""
    with open(os.path.join(DATA_DIR, "promos", f"{client_id}.csv"), newline="") as f:
        return [dict(r, client_id=client_id) for r in csv.DictReader(f)]
