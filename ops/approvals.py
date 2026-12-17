"""
The human approval step: the line between "AI/rules suggested it" and "it happened".

decide()        a named person approves or rejects a queued suggestion
apply_approved() makes approved changes in the store, but only after re-checking:
   - the item has not changed since the suggestion was made (else: 'conflict')
   - the new value still passes the fixed rules
"""
from ops.db import audit, now_iso
from ops.reliability import retry_call


def pending(conn, client_id):
    return conn.execute("SELECT * FROM approvals WHERE client_id=? AND status='pending' ORDER BY id",
                        (client_id,)).fetchall()


def decide(conn, client_id, approval_id, decision, by):
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved or rejected")
    if not by.startswith("human:"):
        raise PermissionError("Only a named person (human:<name>) can approve. AI and rules cannot.")
    cur = conn.execute("UPDATE approvals SET status=?, decided_by=?, decided_at=? "
                       "WHERE id=? AND client_id=? AND status='pending'",
                       (decision, by, now_iso(), approval_id, client_id))
    if cur.rowcount == 1:
        audit(conn, client_id, by, f"suggestion_{decision}", str(approval_id))
    conn.commit()
    return cur.rowcount == 1


def apply_approved(ctx):
    applied = conflicts = 0
    rows = ctx.conn.execute("SELECT * FROM approvals WHERE client_id=? AND status='approved' ORDER BY id",
                            (ctx.client_id,)).fetchall()
    for a in rows:
        if a["workflow"] == "products":
            current = retry_call(ctx, lambda: ctx.store.get_product(a["entity_id"]))
            version, ok = str(current["version"]), _still_valid(a, ctx.config)
        else:  # stock
            current = retry_call(ctx, lambda: ctx.store.get_inventory(a["entity_id"]))
            version, ok = str(current["updated_at"]), a["proposed_value"].isdigit()
        if version != a["entity_version"] or not ok:
            reason = "item changed since suggestion" if version != a["entity_version"] else "fails rules"
            ctx.conn.execute("UPDATE approvals SET status='conflict' WHERE id=?", (a["id"],))
            audit(ctx.conn, ctx.client_id, "system", "apply_blocked", a["entity_id"], {"reason": reason})
            conflicts += 1
        else:
            if a["workflow"] == "products":
                retry_call(ctx, lambda: ctx.store.update_product(a["entity_id"], a["field"], a["proposed_value"]))
            else:
                retry_call(ctx, lambda: ctx.store.set_inventory(a["entity_id"], int(a["proposed_value"])))
            ctx.conn.execute("UPDATE approvals SET status='applied', applied_at=? WHERE id=?", (now_iso(), a["id"]))
            audit(ctx.conn, ctx.client_id, "system", "change_applied", a["entity_id"],
                  {"field": a["field"], "to": a["proposed_value"], "approved_by": a["decided_by"]})
            applied += 1
        ctx.conn.commit()
    return {"applied": applied, "conflicts": conflicts}


def _still_valid(a, cfg):
    if a["field"] == "title":
        return 0 < len(a["proposed_value"]) <= cfg["max_title_len"]
    if a["field"] == "category":
        return a["proposed_value"] in cfg["categories"]
    return False
