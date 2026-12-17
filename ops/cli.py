"""
Command line entry point. Examples:
  python -m ops.cli run all --client all          run every workflow for every store
  python -m ops.cli run stock --client homenest   one workflow, one store
  python -m ops.cli run products --client glowlab --resume <run_id>   continue a crashed run
  python -m ops.cli approvals --client glowlab    see the approval queue
  python -m ops.cli approve 12 --client glowlab --by maya
  python -m ops.cli apply --client glowlab        apply approved changes
  python -m ops.cli replay --client glowlab       retry dead letters once the store is back
  python -m ops.cli summary                       daily monitoring summary
"""
import argparse
import json
import os

from ops import approvals, monitor
from ops.ai import AIClient
from ops.db import connect
from ops.reliability import Ctx
from ops.store import StoreClient
from ops.workflows import WORKFLOWS

ROOT = os.path.join(os.path.dirname(__file__), "..")


def load_env():
    """Read .env (if present) into environment variables. Real secrets stay out of git."""
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v)


def load_clients():
    return json.load(open(os.path.join(ROOT, "config", "clients.json")))["clients"]


def make_ctx(client_id, conn=None, chaos=None, ai=None):
    cfg = load_clients()[client_id]
    return Ctx(client_id=client_id, config=cfg, conn=conn or connect(),
               store=StoreClient(client_id, chaos=chaos), ai=ai or AIClient())


def replay_dead_letters(ctx, workflow):
    """Re-run items parked in the dead letter list (e.g. after an outage ends)."""
    rows = ctx.conn.execute("SELECT id, payload FROM dead_letters WHERE client_id=? AND workflow=? AND status='open'",
                            (ctx.client_id, workflow)).fetchall()
    if not rows:
        return {}
    ids = {json.loads(r["payload"]).get("id") or json.loads(r["payload"]).get("sku") for r in rows}
    # Re-running the workflow is safe: anything already done is skipped as a duplicate.
    stats = WORKFLOWS[workflow](ctx)
    still = {r["entity_id"] for r in ctx.conn.execute(
        "SELECT entity_id FROM dead_letters WHERE client_id=? AND workflow=? AND run_id=?",
        (ctx.client_id, workflow, ctx.run_id))}
    for r in rows:
        eid = json.loads(r["payload"]).get("id") or json.loads(r["payload"]).get("sku")
        if eid not in still:
            ctx.conn.execute("UPDATE dead_letters SET status='replayed' WHERE id=?", (r["id"],))
    ctx.conn.commit()
    return {"replayed": len(ids - still), "still_failing": len(ids & still), **stats}


def main():
    load_env()
    ap = argparse.ArgumentParser(description="Ecommerce ops automation")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("workflow", choices=[*WORKFLOWS, "all"])
    r.add_argument("--client", default="all")
    r.add_argument("--resume")
    for name in ("approvals", "apply", "replay"):
        sub.add_parser(name).add_argument("--client", required=True)
    for name in ("approve", "reject"):
        p = sub.add_parser(name)
        p.add_argument("approval_id", type=int)
        p.add_argument("--client", required=True)
        p.add_argument("--by", required=True, help="your name, recorded in the audit log")
    sub.add_parser("summary")
    a = ap.parse_args()

    clients = load_clients()
    conn = connect()
    if a.cmd == "run":
        targets = list(clients) if a.client == "all" else [a.client]
        flows = list(WORKFLOWS) if a.workflow == "all" else [a.workflow]
        for cid in targets:
            for wf in flows:
                ctx = make_ctx(cid, conn)
                stats = WORKFLOWS[wf](ctx, resume_run_id=a.resume)
                print(f"{cid:14} {wf:9} {ctx.run_id}  {stats}")
    elif a.cmd == "approvals":
        for row in approvals.pending(conn, a.client):
            print(f"#{row['id']:<5} {row['workflow']:8} {row['entity_id']:10} {row['field']}: "
                  f"{row['current_value']!r} -> {row['proposed_value']!r}  ({row['source']})")
    elif a.cmd in ("approve", "reject"):
        ok = approvals.decide(conn, a.client, a.approval_id, {"approve": "approved", "reject": "rejected"}[a.cmd], f"human:{a.by}")
        print("done" if ok else "not found or already decided")
    elif a.cmd == "apply":
        print(approvals.apply_approved(make_ctx(a.client, conn)))
    elif a.cmd == "replay":
        for wf in WORKFLOWS:
            print(wf, replay_dead_letters(make_ctx(a.client, conn), wf))
    elif a.cmd == "summary":
        print(monitor.daily_summary(conn, clients))


if __name__ == "__main__":
    main()
