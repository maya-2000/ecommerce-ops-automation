"""
Fake data generator for 3 test stores.

Creates products, store stock, a warehouse stock sheet, a promotion plan and orders,
and deliberately plants known mistakes in them. Every planted mistake is written to
data/answer_key.json, so we can later measure how many the workflows catch.

It also plants "decoys": records that LOOK suspicious but are actually fine
(e.g. a title exactly at the length limit). If a workflow flags a decoy, that is
a false alarm, and we count it.

Usage:  python scripts/generate_data.py            (same seed = same data every time)
"""
import argparse
import csv
import json
import os
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ops.catalog import ADJECTIVES, COLOURS, VOCAB  # noqa: E402
from ops.db import DATA_DIR  # noqa: E402

PREFIX = {"urban_threads": "UT", "homenest": "HN", "glowlab": "GL"}
STUFFING = ["Free Shipping", "Best Seller", "New Arrival 2026", "Limited Stock", "Gift Idea",
            "Top Rated", "Singapore Ready Stock", "Hot Deal", "Must Have", "Viral Pick"]

NOTES = {  # realistic free-text order notes, with the label a careful human would give
    "address_change": ["Hi, I moved last week, please send to Blk 221 Bishan St 21 #05-12 instead",
                       "Can you deliver to my office? 1 Raffles Place, level 20",
                       "wrong address on my account!! new one is 45 Jurong West St 42",
                       "pls update address to my parents place, same postal as before but unit #08-03"],
    "cancellation_request": ["Please cancel this order, bought by mistake",
                             "I don't want this anymore, can I get refund before it ships",
                             "ordered twice by accident, cancel one of them pls",
                             "changed my mind, no longer need it"],
    "complaint": ["My last order arrived damaged, hope this one is packed better",
                  "Still waiting for my previous parcel, very unhappy",
                  "you sent the wrong item last time, please check carefully",
                  "delivery was super late last time, terrible experience"],
    "delivery_instruction": ["Leave at the door if no one answers", "Pls pass to the guard house",
                             "Call before delivering", "It's a gift, no invoice in the box please",
                             "Deliver after 6pm on weekdays"],
    "other": ["Thanks!", "Love your shop :)", "Is there a matching pillowcase?",
              "Don't cancel please, I paid by PayNow just now",          # tricky: says 'cancel' but isn't
              "Is this the same as the one I bought in March?"],
}


def iso(dt):
    return dt.isoformat(timespec="seconds")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", type=int, default=400, help="products per store")
    ap.add_argument("--orders", type=int, default=1700, help="orders per store")
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    now = datetime.now(timezone.utc)
    cfg = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config", "clients.json")))["clients"]
    os.makedirs(os.path.join(DATA_DIR, "warehouse"), exist_ok=True)
    os.makedirs(os.path.join(DATA_DIR, "promos"), exist_ok=True)
    for f in ("store.db", "ops.db"):          # start clean every time
        p = os.path.join(DATA_DIR, f)
        if os.path.exists(p):
            os.remove(p)

    db = sqlite3.connect(os.path.join(DATA_DIR, "store.db"))
    db.executescript("""
      CREATE TABLE products (client_id TEXT, id TEXT, title TEXT, price REAL, cost REAL, category TEXT,
                             image_url TEXT, weight_g REAL, updated_at TEXT, version INTEGER,
                             PRIMARY KEY (client_id, id));
      CREATE TABLE inventory (client_id TEXT, sku TEXT, qty INTEGER, updated_at TEXT, PRIMARY KEY (client_id, sku));
      CREATE TABLE orders (client_id TEXT, id TEXT, created_at TEXT, sku TEXT, qty INTEGER, address_line TEXT,
                           postal_code TEXT, payment_status TEXT, customer_note TEXT, updated_at TEXT,
                           PRIMARY KEY (client_id, id));
    """)
    key = {"errors": [], "decoys": [], "true_category": {}}

    def err(client, wf, eid, etype, **extra):
        key["errors"].append({"client_id": client, "workflow": wf, "entity_id": eid, "error_type": etype, **extra})

    def decoy(client, wf, eid, kind):
        key["decoys"].append({"client_id": client, "workflow": wf, "entity_id": eid, "kind": kind})

    for client, c in cfg.items():
        px, cats = PREFIX[client], c["categories"]
        other_cats = [x for k, v in cfg.items() if k != client for x in v["categories"]]

        # ---------------- products ----------------
        products = []
        for i in range(1, args.products + 1):
            cat = rng.choice(cats)
            title = f"{rng.choice(ADJECTIVES)} {rng.choice(VOCAB[cat])} - {rng.choice(COLOURS)}"
            price = round(rng.uniform(9, 250), 2)
            p = dict(client_id=client, id=f"{px}-P{i:04d}", title=title, price=price,
                     cost=round(price * rng.uniform(0.25, 0.6), 2), category=cat,
                     image_url=f"https://cdn.example.com/{client}/{px}-P{i:04d}.jpg",
                     weight_g=rng.choice([80, 150, 250, 400, 600, 900, 1500]),
                     updated_at=iso(now - timedelta(hours=rng.uniform(0, 48))), version=1)
            key["true_category"][p["id"]] = cat
            products.append(p)

        idx = list(range(len(products)))
        rng.shuffle(idx)
        n_err = len(products) // 10                    # ~10% of products get one planted error
        seeded, decoys = idx[:n_err], idx[n_err:n_err + 15]
        types = ["missing_image", "invalid_price", "invalid_category", "missing_weight", "title_too_long"]
        for k, j in enumerate(seeded):
            p, t = products[j], types[k % len(types)]
            if t == "missing_image":
                p["image_url"] = rng.choice(["", None, "   "])
            elif t == "invalid_price":
                p["price"] = rng.choice([0, 0.0, -5.0, None])
            elif t == "invalid_category":
                p["category"] = rng.choice([rng.choice(other_cats), "", p["category"][:-1] + "s" + p["category"][-1], "Misc"])
            elif t == "missing_weight":
                p["weight_g"] = rng.choice([None, 0])
            elif t == "title_too_long":
                while len(p["title"]) <= c["max_title_len"]:
                    p["title"] += " | " + rng.choice(STUFFING)
            err(client, "products", p["id"], t)
        for j in decoys:                               # titles EXACTLY at the limit: valid
            p = products[j]
            p["title"] = (p["title"] + " " + "x" * 200)[:c["max_title_len"] - 1] + "!"
            decoy(client, "products", p["id"], "title_exactly_at_limit")
        bad_products = {products[j]["id"] for j in seeded} | {products[j]["id"] for j in decoys}
        for p in products:
            db.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?)", tuple(p.values()))
        clean = [p for p in products if p["id"] not in bad_products]

        # ---------------- stock: store vs warehouse sheet ----------------
        rng.shuffle(clean)
        sold_out = clean[:10]                          # genuinely 0 in both: orders for these = out-of-stock exceptions
        stock_seeded = clean[10:34]                    # 24 planted mismatches
        missing_rows = clean[34:37]                    # 3 SKUs missing from the warehouse sheet
        messy_sku = clean[37:52]                       # decoys: same SKU typed in lowercase with spaces
        promo_pool = clean[52:]
        snapshot = iso(now - timedelta(minutes=45))
        wh_rows, store_qty = [], {}
        mismatch_types = ["oversell_risk", "hidden_stock", "undercount"]
        for p in products:
            q = 0 if p in sold_out else rng.randint(5, 120)
            store_qty[p["id"]], wh = q, q
            if p in stock_seeded:
                t = mismatch_types[stock_seeded.index(p) % 3]
                if t == "oversell_risk":
                    wh, store_qty[p["id"]] = rng.choice([0, max(0, q - rng.randint(3, 20))]), q
                elif t == "hidden_stock":
                    store_qty[p["id"]] = 0
                else:
                    store_qty[p["id"]] = max(1, q - rng.randint(3, 20))
                    wh = store_qty[p["id"]] + rng.randint(3, 20)
                err(client, "stock", p["id"], "stock_mismatch", mismatch_type=t)
            if p in missing_rows:
                err(client, "stock", p["id"], "missing_from_warehouse_sheet")
                continue
            sku = f"  {p['id'].lower()} " if p in messy_sku else p["id"]
            if p in messy_sku:
                decoy(client, "stock", p["id"], "sku_formatting_in_sheet")
            wh_rows.append({"sku": sku, "qty": wh, "snapshot_at": snapshot})
        for sku, q in store_qty.items():
            db.execute("INSERT INTO inventory VALUES (?,?,?,?)", (client, sku, q, iso(now)))
        with open(os.path.join(DATA_DIR, "warehouse", f"{client}.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["sku", "qty", "snapshot_at"])
            w.writeheader()
            w.writerows(wh_rows)

        # ---------------- promotion plan ----------------
        promos, pid = [], 0
        max_d, m = c["max_discount_pct"], c["min_margin_pct"] / 100
        start0 = date(2026, 11, 1)

        def floor_pct(p):   # biggest discount that still keeps the margin floor
            return (1 - p["cost"] * (1 + m) / p["price"]) * 100

        def add(p, d, s, e, etype=None, dk=None):
            nonlocal pid
            pid += 1
            promo = {"promo_id": f"{px}-PR{pid:03d}", "sku": p["id"], "discount_pct": d,
                     "start_date": s.isoformat(), "end_date": e.isoformat()}
            promos.append(promo)
            if etype:
                err(client, "promos", promo["promo_id"], etype)
            if dk:
                decoy(client, "promos", promo["promo_id"], dk)
            return promo

        pool = sorted(promo_pool, key=lambda p: p["cost"] / p["price"])
        low_cost, high_cost, mid = pool[:30], pool[-30:], pool[30:-30]
        used = set()

        def pick(group, ok):
            for p in group:
                if p["id"] not in used and ok(p):
                    used.add(p["id"])
                    return p
            raise RuntimeError("generator ran out of suitable products")

        for _ in range(90):                            # clean promos
            p = pick(mid, lambda p: floor_pct(p) > 6)
            d = rng.randint(5, int(min(max_d, floor_pct(p))) - 1)
            s = start0 + timedelta(days=rng.randint(0, 40))
            add(p, d, s, s + timedelta(days=rng.randint(1, 14)))
        clean_promos = list(promos)
        for _ in range(6):                             # over the client's max discount (margin still OK)
            p = pick(low_cost, lambda p: floor_pct(p) > max_d + 6)
            add(p, rng.randint(max_d + 1, int(min(floor_pct(p), max_d + 15))), start0, start0 + timedelta(days=7), "over_max_discount")
        for _ in range(6):                             # end date before start date
            p = pick(mid, lambda p: floor_pct(p) > 6)
            s = start0 + timedelta(days=rng.randint(5, 30))
            add(p, 10 if floor_pct(p) > 11 else 5, s, s - timedelta(days=rng.randint(1, 5)), "end_before_start")
        for _ in range(6):                             # below margin floor (within max discount)
            p = pick(high_cost, lambda p: floor_pct(p) + 2 < max_d)
            add(p, rng.randint(int(floor_pct(p)) + 2, max_d), start0, start0 + timedelta(days=7), "below_margin_floor")
        for base in rng.sample(clean_promos, 6):       # overlapping promo on the same SKU
            p = next(x for x in products if x["id"] == base["sku"])
            s = date.fromisoformat(base["start_date"]) + timedelta(days=1)
            add(p, base["discount_pct"], s, s + timedelta(days=5), "overlapping_promo")
        p = pick(low_cost, lambda p: floor_pct(p) >= max_d)                  # decoys
        add(p, max_d, start0, start0 + timedelta(days=3), dk="discount_exactly_at_max")
        p = pick(mid, lambda p: floor_pct(p) > 6)
        add(p, 5, start0, start0, dk="single_day_promo")
        for base in [x for x in rng.sample(clean_promos, 10) if x["sku"] not in {e["sku"] for e in promos[90:]}][:3]:
            p = next(x for x in products if x["id"] == base["sku"])
            s = date.fromisoformat(base["end_date"]) + timedelta(days=1)      # back-to-back, not overlapping
            add(p, base["discount_pct"], s, s + timedelta(days=3), dk="back_to_back_promo")
        with open(os.path.join(DATA_DIR, "promos", f"{client}.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(promos[0]))
            w.writeheader()
            w.writerows(promos)

        # ---------------- orders ----------------
        in_stock = [p for p in products if store_qty[p["id"]] >= 5 and p not in stock_seeded]
        labels = list(NOTES)
        for i in range(1, args.orders + 1):
            oid = f"{px}-O{i:05d}"
            o = dict(client_id=client, id=oid, created_at=iso(now - timedelta(hours=rng.uniform(0, 48))),
                     sku=rng.choice(in_stock)["id"], qty=rng.randint(1, 2),
                     address_line=f"Blk {rng.randint(1, 999)} Street {rng.randint(1, 99)} #{rng.randint(1, 20):02d}-{rng.randint(1, 300):02d}",
                     postal_code=f"{rng.randint(10, 82)}{rng.randint(0, 9999):04d}", payment_status="paid",
                     customer_note=None, updated_at=None)
            r = rng.random()
            if r < 0.03:
                o["postal_code"] = rng.choice(["", None, "5600", "S12345", "  "])
                err(client, "orders", oid, "incomplete_address")
            elif r < 0.05:
                o["payment_status"] = "flagged"
                err(client, "orders", oid, "payment_flagged")
            elif r < 0.065:
                o["sku"] = rng.choice(sold_out)["id"]
                err(client, "orders", oid, "out_of_stock_after_purchase")
            elif r < 0.16:
                lab = rng.choice(labels)
                o["customer_note"] = rng.choice(NOTES[lab])
                if lab in ("address_change", "cancellation_request", "complaint"):
                    err(client, "orders", oid, lab, source="note")
                else:
                    decoy(client, "orders", oid, f"harmless_note:{lab}")
            o["updated_at"] = o["created_at"]
            db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)", tuple(o.values()))

    db.commit()
    with open(os.path.join(DATA_DIR, "answer_key.json"), "w") as f:
        json.dump(key, f, indent=1)

    from collections import Counter
    by_wf = Counter(e["workflow"] for e in key["errors"])
    print(f"Generated {len(cfg)} stores, {args.products * len(cfg)} products, {args.orders * len(cfg)} orders")
    print(f"Planted errors: {len(key['errors'])} {dict(by_wf)}; decoys: {len(key['decoys'])}")


if __name__ == "__main__":
    main()
