"""
The four workflows. Each one is just:  get the items  ->  check each item.
All the safety (duplicates, staleness, retries, dead letters, checkpoints,
client separation, audit) comes from run_items() in reliability.py.
"""
from datetime import datetime, timezone

from ops import rules
from ops.db import audit, insert_ignore, now_iso
from ops.reliability import retry_call, run_items
from ops.store import read_promo_plan, read_warehouse_sheet


def _finding(ctx, wf, entity_id, error_type, severity, detail):
    if insert_ignore(ctx.conn, "findings", dict(
            client_id=ctx.client_id, workflow=wf, run_id=ctx.run_id, entity_id=entity_id,
            error_type=error_type, severity=severity, detail=detail, created_at=now_iso())):
        ctx.bump("findings")
    audit(ctx.conn, ctx.client_id, "rule", "check_failed", entity_id, {"type": error_type, "detail": detail}, ctx.run_id)


def _propose(ctx, wf, entity_id, version, field, current, proposed, source, reason):
    """Put a suggested change in the approval queue. It is NOT applied here."""
    if insert_ignore(ctx.conn, "approvals", dict(
            client_id=ctx.client_id, workflow=wf, entity_id=entity_id, entity_version=str(version),
            field=field, current_value=str(current), proposed_value=str(proposed), source=source,
            reason=reason, status="pending", created_at=now_iso())):
        ctx.bump("approvals_created")
        audit(ctx.conn, ctx.client_id, source, "suggestion_queued", entity_id,
              {"field": field, "from": current, "to": proposed}, ctx.run_id)


# ====================================================================== 1. product data check
def run_products(ctx, **kw):
    items = retry_call(ctx, ctx.store.list_products)

    def handle(ctx, item):
        p = retry_call(ctx, lambda: ctx.store.get_product(item["id"]))   # fresh copy of this product
        issues = rules.product_issues(p, ctx.config)
        if not issues:
            audit(ctx.conn, ctx.client_id, "rule", "check_passed", p["id"], run_id=ctx.run_id)
        for etype, sev, detail in issues:
            _finding(ctx, "products", p["id"], etype, sev, detail)
            if etype in ("title_too_long", "invalid_category") and ctx.ai:
                _ai_fix(ctx, p, etype)
            # missing image / price / weight: AI must NOT invent these. A person fixes them.

    return run_items(ctx, "products", items, key_fn=lambda p: f"{p['id']}:v{p['version']}", handle=handle, **kw)


def _ai_fix(ctx, p, issue):
    field = "title" if issue == "title_too_long" else "category"
    ctx.bump("ai_calls")
    try:
        raw = ctx.ai.suggest_product_fix(p, issue, ctx.config)
    except Exception as e:              # AI down: the finding still stands, a person fixes it
        ctx.bump("ai_errors")
        audit(ctx.conn, ctx.client_id, ctx.ai.actor, "ai_error", p["id"], {"error": str(e)}, ctx.run_id)
        return
    value, problem = ctx.ai.validate_product_fix(raw, issue, ctx.config)
    if problem:
        ctx.bump("ai_rejected")
        audit(ctx.conn, ctx.client_id, "rule", "ai_suggestion_rejected", p["id"],
              {"reason": problem, "raw": raw[:200]}, ctx.run_id)
        return
    _propose(ctx, "products", p["id"], p["version"], field, p[field], value, ctx.ai.actor,
             f"AI suggestion for {issue}")


# ====================================================================== 2. promotion validation
def run_promos(ctx, **kw):
    plan = read_promo_plan(ctx.client_id)

    def handle(ctx, promo):
        product = retry_call(ctx, lambda: ctx.store.get_product(promo["sku"]))
        issues = rules.promo_issues(promo, product, plan, ctx.config)
        for etype, sev, detail in issues:
            _finding(ctx, "promos", promo["promo_id"], etype, sev, detail)
        decision = ("blocked" if any(s == "block" for _, s, _ in issues)
                    else "flagged" if issues else "cleared")
        ctx.bump(f"promos_{decision}")
        audit(ctx.conn, ctx.client_id, "rule", f"promo_{decision}", promo["promo_id"], run_id=ctx.run_id)

    for p in plan:
        p["id"] = p["promo_id"]
    key = lambda p: f"{p['promo_id']}:{p['sku']}:{p['discount_pct']}:{p['start_date']}:{p['end_date']}"
    return run_items(ctx, "promos", plan, key_fn=key, handle=handle, **kw)


# ====================================================================== 3. stock reconciliation
def run_stock(ctx, **kw):
    sheet = read_warehouse_sheet(ctx.client_id)
    wh = {r["sku"].strip().upper(): r for r in sheet}          # tolerate " ut-p0001 " style typing
    snapshot = max(r["snapshot_at"] for r in sheet)
    items = [{"client_id": ctx.client_id, "sku": p["id"],
              "wh_qty": int(wh[p["id"]]["qty"]) if p["id"] in wh else None, "snapshot_at": snapshot}
             for p in retry_call(ctx, ctx.store.list_products)]

    def stale(ctx, item):
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(item["snapshot_at"])).total_seconds() / 3600
        limit = ctx.config["stock_snapshot_max_age_hours"]
        return f"warehouse sheet is {age_h:.1f}h old (limit {limit}h)" if age_h > limit else None

    def handle(ctx, item):
        inv = retry_call(ctx, lambda: ctx.store.get_inventory(item["sku"]))
        if item["wh_qty"] is None:
            _finding(ctx, "stock", item["sku"], "missing_from_warehouse_sheet", "review",
                     "SKU is on the store but not in the warehouse sheet")
            return
        mismatch = rules.stock_mismatch(inv["qty"], item["wh_qty"])
        if not mismatch:
            return
        mtype, explanation = mismatch
        _finding(ctx, "stock", item["sku"], "stock_mismatch",
                 "block" if mtype == "oversell_risk" else "review", f"[{mtype}] {explanation}")
        _propose(ctx, "stock", item["sku"], inv["updated_at"], "stock", inv["qty"], item["wh_qty"],
                 "rule", explanation + " Proposed: set store stock to the warehouse figure.")

    return run_items(ctx, "stock", items, key_fn=lambda i: f"{i['sku']}:{i['snapshot_at']}",
                     handle=handle, stale_fn=stale, **kw)


# ====================================================================== 4. order exception routing
EXCEPTION_LABELS = {"address_change", "cancellation_request", "complaint"}


def run_orders(ctx, **kw):
    items = retry_call(ctx, ctx.store.list_orders)

    def handle(ctx, order):
        inv = retry_call(ctx, lambda: ctx.store.get_inventory(order["sku"]))
        found = [(t, "rule") for t in rules.order_issues(order, inv["qty"] if inv else None)]
        note = (order.get("customer_note") or "").strip()
        if note and ctx.ai:                      # AI only for the messy free-text part
            ctx.bump("ai_calls")
            try:
                label, problem = ctx.ai.validate_note_label(ctx.ai.classify_note(note))
            except Exception as e:
                label, problem = None, f"AI error: {e}"
            if problem:                          # bad or missing AI answer: a person reads the note
                ctx.bump("ai_rejected")
                audit(ctx.conn, ctx.client_id, "rule", "ai_output_rejected", order["id"], {"reason": problem}, ctx.run_id)
                found.append(("manual_review", "fallback"))
            elif label in EXCEPTION_LABELS:
                found.append((label, ctx.ai.actor))
        for etype, method in found:
            team = ctx.config["routing"][etype]
            if insert_ignore(ctx.conn, "exceptions", dict(
                    client_id=ctx.client_id, order_id=order["id"], exception_type=etype, route_to=team,
                    method=method, status="open", created_at=now_iso())):
                ctx.bump("exceptions_routed")
            audit(ctx.conn, ctx.client_id, method if method != "fallback" else "rule", "order_routed",
                  order["id"], {"type": etype, "to": team}, ctx.run_id)

    return run_items(ctx, "orders", items, key_fn=lambda o: f"{o['id']}:{o['updated_at']}", handle=handle, **kw)


WORKFLOWS = {"products": run_products, "promos": run_promos, "stock": run_stock, "orders": run_orders}
