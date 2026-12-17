"""
The fixed business rules. No AI here: these are plain, predictable checks an ops
lead can read and agree with. Thresholds come from config/clients.json.

Each check returns a list of (error_type, severity, detail).
  severity "block"  = must not go live / must be fixed
  severity "review" = a person should look at it
"""
import re
from datetime import date


def blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


# ---------------------------------------------------------------- products
def product_issues(p, cfg):
    issues = []
    if blank(p.get("image_url")):
        issues.append(("missing_image", "block", "No product image"))
    if p.get("price") is None or p["price"] <= 0:
        issues.append(("invalid_price", "block", f"Price is {p.get('price')!r}"))
    if (p.get("category") or "").strip() not in cfg["categories"]:
        issues.append(("invalid_category", "block", f"Category {p.get('category')!r} is not one of this store's categories"))
    if p.get("weight_g") is None or p["weight_g"] <= 0:
        issues.append(("missing_weight", "block", "No shipping weight, so shipping fees cannot be calculated"))
    if len(p.get("title") or "") > cfg["max_title_len"]:
        issues.append(("title_too_long", "review", f"Title is {len(p['title'])} chars, limit {cfg['max_title_len']}"))
    return issues


# ---------------------------------------------------------------- promotions
def promo_issues(promo, product, all_promos, cfg):
    issues = []
    d = float(promo["discount_pct"])
    start, end = date.fromisoformat(promo["start_date"]), date.fromisoformat(promo["end_date"])
    if d > cfg["max_discount_pct"]:
        issues.append(("over_max_discount", "block", f"{d:g}% is above the {cfg['max_discount_pct']}% limit"))
    if end < start:
        issues.append(("end_before_start", "block", f"Ends {end} before it starts {start}"))
    if product is None or not product.get("price") or product["price"] <= 0 or product.get("cost") is None:
        issues.append(("product_data_invalid", "block", "Cannot check margin: product price or cost missing"))
    else:
        sale_price = product["price"] * (1 - d / 100)
        floor = product["cost"] * (1 + cfg["min_margin_pct"] / 100)
        if sale_price < floor:
            issues.append(("below_margin_floor", "block",
                           f"Sale price {sale_price:.2f} is below the margin floor {floor:.2f}"))
    for other in all_promos:   # an earlier-planned promo on the same SKU whose dates overlap
        if other["sku"] == promo["sku"] and other["promo_id"] < promo["promo_id"]:
            s2, e2 = date.fromisoformat(other["start_date"]), date.fromisoformat(other["end_date"])
            if start <= e2 and s2 <= end:
                issues.append(("overlapping_promo", "review", f"Overlaps {other['promo_id']} ({s2} to {e2})"))
                break
    return issues


# ---------------------------------------------------------------- stock
def stock_mismatch(store_qty, wh_qty):
    """Returns (type, plain-English explanation) or None if the numbers agree."""
    if store_qty == wh_qty:
        return None
    if store_qty > wh_qty:
        return ("oversell_risk", f"Store shows {store_qty} but the warehouse has {wh_qty}. "
                f"Customers could buy {store_qty - wh_qty} units that do not exist.")
    if store_qty == 0:
        return ("hidden_stock", f"Store shows 0 (sold out) but the warehouse has {wh_qty}. Lost sales.")
    return ("undercount", f"Store shows {store_qty} but the warehouse has {wh_qty}. "
            f"{wh_qty - store_qty} units are not being offered.")


# ---------------------------------------------------------------- orders
def order_issues(order, store_qty):
    issues = []
    postal = (order.get("postal_code") or "").strip()
    if blank(order.get("address_line")) or not re.fullmatch(r"\d{6}", postal):  # Singapore postal codes: 6 digits
        issues.append("incomplete_address")
    if order.get("payment_status") == "flagged":
        issues.append("payment_flagged")
    if store_qty is not None and store_qty < order["qty"]:
        issues.append("out_of_stock_after_purchase")
    return issues
