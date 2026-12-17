"""
Runs every test scenario on fresh fake data and writes the results table:
    results/results.md   (for the README and case study)
    results/results.json (raw numbers)

Every number in the results comes from an actual run of this script.
Usage:  python tests/run_scenarios.py
"""
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

os.environ["RETRY_BASE_SECONDS"] = "0.001"   # keep backoff waits tiny so tests run fast
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)

from ops import approvals                       # noqa: E402
from ops.ai import AIClient                     # noqa: E402
from ops.cli import load_clients, make_ctx, replay_dead_letters  # noqa: E402
from ops.db import DATA_DIR, connect            # noqa: E402
from ops.store import Chaos                     # noqa: E402
from ops.workflows import WORKFLOWS             # noqa: E402

CLIENTS = list(load_clients())
R = {}           # all results end up here


def fresh_data():
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "generate_data.py")], check=True, capture_output=True)
    return json.load(open(os.path.join(DATA_DIR, "answer_key.json"))), connect()


def run_all(conn, ai=None, chaos=None):
    stats, timings = {}, {}
    for cid in CLIENTS:
        for wf, fn in WORKFLOWS.items():
            ctx = make_ctx(cid, conn, chaos=chaos, ai=ai or AIClient(mode="mock"))
            t = time.perf_counter()
            stats[(cid, wf)] = fn(ctx)
            timings.setdefault(wf, []).append(time.perf_counter() - t)
    return stats, timings


def detected(conn):
    """Everything the workflows flagged, as a set of (client, workflow, entity, type)."""
    out = {(r[0], r[1], r[2], r[3]) for r in conn.execute("SELECT client_id, workflow, entity_id, error_type FROM findings")}
    out |= {(r[0], "orders", r[1], r[2]) for r in conn.execute("SELECT client_id, order_id, exception_type FROM exceptions")}
    return out


def table_counts(conn):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("findings", "approvals", "exceptions", "dead_letters")}


# ------------------------------------------------------------------ 1. baseline: catch rate + false alarms
def scenario_baseline():
    key, conn = fresh_data()
    stats, timings = run_all(conn)
    found = detected(conn)
    seeded = {(e["client_id"], e["workflow"], e["entity_id"], e["error_type"]) for e in key["errors"]}
    decoy_ids = {(d["client_id"], d["workflow"], d["entity_id"]) for d in key["decoys"]}
    rows = []
    for wf in WORKFLOWS:
        s = {x for x in seeded if x[1] == wf}
        f = {x for x in found if x[1] == wf}
        rows.append({"workflow": wf, "seeded": len(s), "caught": len(s & f), "missed": sorted(s - f)[:10],
                     "false_alarms": len(f - s),
                     "false_alarm_examples": sorted(f - s)[:5],
                     "decoys": sum(1 for d in decoy_ids if d[1] == wf),
                     "decoys_flagged": sum(1 for x in f if (x[0], x[1], x[2]) in decoy_ids)})
    truth = {e["entity_id"]: e["mismatch_type"] for e in key["errors"] if e.get("mismatch_type")}
    got = {r[0]: r[1].split("]")[0][1:] for r in conn.execute(
        "SELECT entity_id, detail FROM findings WHERE workflow='stock' AND error_type='stock_mismatch'")}
    cat = conn.execute("SELECT entity_id, proposed_value FROM approvals WHERE field='category'").fetchall()
    R["baseline"] = {
        "volume": {"stores": len(CLIENTS), "products": 1200, "promos": sum(s["processed"] for (c, w), s in stats.items() if w == "promos"),
                   "stock_lines": 1200, "orders": 5100},
        "detection": rows,
        "stock_explained_correctly": f"{sum(truth.get(k) == v for k, v in got.items())}/{len(truth)}",
        "ai_category_suggestions_correct": f"{sum(key['true_category'][e] == v for e, v in cat)}/{len(cat)}",
        "seconds_per_run": {wf: round(sum(t) / len(t), 2) for wf, t in timings.items()},
        "counts": table_counts(conn),
    }
    return conn


# ------------------------------------------------------------------ 2. duplicate events
def scenario_duplicates(conn):
    before = table_counts(conn)
    stats, _ = run_all(conn)      # every event delivered a second time
    after = table_counts(conn)
    R["duplicates"] = {"events_replayed": sum(s.get("duplicates_skipped", 0) for s in stats.values()),
                       "new_records_created": {k: after[k] - before[k] for k in after}}


# ------------------------------------------------------------------ 3. stale data
def scenario_stale():
    _, conn = fresh_data()
    path = os.path.join(DATA_DIR, "warehouse", "homenest.csv")
    rows = list(csv.DictReader(open(path)))
    old = (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat(timespec="seconds")
    for r in rows:
        r["snapshot_at"] = old
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    s = WORKFLOWS["stock"](make_ctx("homenest", conn))
    proposals = conn.execute("SELECT COUNT(*) FROM approvals WHERE client_id='homenest'").fetchone()[0]
    R["stale"] = {"items_skipped_as_stale": s.get("stale_skipped", 0), "proposals_created": proposals}


# ------------------------------------------------------------------ 4. rate limits
def scenario_rate_limit(baseline_found):
    _, conn = fresh_data()
    chaos = Chaos(rate_limit_rate=0.25, outage_rate=0.05, seed=3)
    stats, _ = run_all(conn, chaos=chaos)
    dl = conn.execute("SELECT COUNT(*) FROM dead_letters").fetchone()[0]
    for cid in CLIENTS:              # store calmed down: replay what was parked
        for wf in WORKFLOWS:
            replay_dead_letters(make_ctx(cid, conn), wf)
    R["rate_limit"] = {"store_calls": chaos.calls, "retries": sum(s.get("retries", 0) for s in stats.values()),
                       "dead_lettered": dl,
                       "open_dead_letters_after_replay": conn.execute("SELECT COUNT(*) FROM dead_letters WHERE status='open'").fetchone()[0],
                       "final_results_match_clean_run": detected(conn) == baseline_found}


# ------------------------------------------------------------------ 5. lasting outage on some items
def scenario_outage(baseline_found):
    _, conn = fresh_data()
    down = {f"GL-P{i:04d}" for i in range(1, 26)}
    ctx = make_ctx("glowlab", conn, chaos=Chaos(down_ids=down))
    s = WORKFLOWS["products"](ctx)
    dl = conn.execute("SELECT COUNT(*) FROM dead_letters WHERE status='open'").fetchone()[0]
    rep = replay_dead_letters(make_ctx("glowlab", conn), "products")     # outage over
    for cid in CLIENTS:
        for wf in WORKFLOWS:
            if (cid, wf) != ("glowlab", "products"):
                WORKFLOWS[wf](make_ctx(cid, conn))
    R["outage"] = {"items_unreachable": len(down), "dead_lettered": dl, "processed_during_outage": s["processed"],
                   "recovered_on_replay": rep.get("replayed"), "lost": rep.get("still_failing"),
                   "final_results_match_clean_run": detected(conn) == baseline_found}


# ------------------------------------------------------------------ 6. crash halfway through a run
def scenario_crash(baseline_found):
    _, conn = fresh_data()
    ctx = make_ctx("urban_threads", conn)
    try:
        WORKFLOWS["orders"](ctx, crash_after=800)
    except Exception as e:
        crashed_run, msg = ctx.run_id, str(e)
    status = conn.execute("SELECT status, next_index FROM runs WHERE run_id=?", (crashed_run,)).fetchone()
    ctx2 = make_ctx("urban_threads", conn)
    s = WORKFLOWS["orders"](ctx2, resume_run_id=crashed_run)
    done = conn.execute("SELECT COUNT(*), COUNT(DISTINCT event_key) FROM processed WHERE client_id='urban_threads' AND workflow='orders'").fetchone()
    for cid in CLIENTS:
        for wf in WORKFLOWS:
            if (cid, wf) != ("urban_threads", "orders"):
                WORKFLOWS[wf](make_ctx(cid, conn))
    R["crash"] = {"crash": msg, "status_left_behind": status["status"], "checkpoint_at": status["next_index"],
                  "skipped_on_resume_as_already_done": s.get("resumed_skipped", 0),
                  "orders_processed_total": done[0], "orders_processed_twice": done[0] - done[1],
                  "final_results_match_clean_run": detected(conn) == baseline_found}


# ------------------------------------------------------------------ 7. bad AI output
def scenario_bad_ai():
    _, conn = fresh_data()
    ai = AIClient(mode="mock", bad_output_rate=0.3, seed=5)
    stats, _ = run_all(conn, ai=ai)
    cfg = load_clients()
    bad = 0
    for a in conn.execute("SELECT client_id, field, proposed_value FROM approvals WHERE workflow='products'"):
        c = cfg[a[0]]
        ok = (len(a[2]) <= c["max_title_len"] and a[2].strip()) if a[1] == "title" else a[2] in c["categories"]
        bad += 0 if ok else 1
    R["bad_ai"] = {"ai_calls": ai.calls, "bad_answers_injected_approx": "30%",
                   "rejected_by_validation": sum(s.get("ai_rejected", 0) for s in stats.values()),
                   "invalid_suggestions_reaching_approval_queue": bad,
                   "orders_sent_to_manual_review_instead": conn.execute(
                       "SELECT COUNT(*) FROM exceptions WHERE exception_type='manual_review'").fetchone()[0]}


# ------------------------------------------------------------------ 8. client separation
def scenario_isolation():
    _, conn = fresh_data()
    ctx = make_ctx("urban_threads", conn)
    foreign = make_ctx("glowlab", conn).store.list_products()[:5]
    real = ctx.store.list_products
    ctx.store.list_products = lambda: real() + foreign       # a bug/feed error mixes in another store's items
    s = WORKFLOWS["products"](ctx)
    run_all(conn)
    leaks = 0
    prefix = {"urban_threads": "UT-", "homenest": "HN-", "glowlab": "GL-"}
    for t, col in (("findings", "entity_id"), ("approvals", "entity_id"), ("exceptions", "order_id"), ("dead_letters", "entity_id")):
        for cid, eid in conn.execute(f"SELECT client_id, {col} FROM {t}"):
            leaks += 0 if eid.startswith(prefix[cid]) else 1
    R["isolation"] = {"foreign_items_injected": len(foreign), "blocked": s.get("isolation_blocked", 0),
                      "cross_client_rows_in_database": leaks}


# ------------------------------------------------------------------ 9. approval controls
def scenario_approvals():
    _, conn = fresh_data()
    run_all(conn)
    ctx = make_ctx("glowlab", conn)
    try:
        approvals.decide(conn, "glowlab", 1, "approved", "ai:mock")
        ai_blocked = False
    except PermissionError:
        ai_blocked = True
    queue = [a for a in approvals.pending(conn, "glowlab") if a["workflow"] == "products"][:10]
    for a in queue:
        approvals.decide(conn, "glowlab", a["id"], "approved", "human:maya")
    ctx.store.update_product(queue[0]["entity_id"], "weight_g", 999)   # someone edits it before apply
    res = approvals.apply_approved(ctx)
    applied_before = conn.execute("SELECT COUNT(*) FROM approvals WHERE status='applied'").fetchone()[0]
    approvals.apply_approved(ctx)      # running apply twice must not double-apply
    R["approvals"] = {"ai_can_approve": not ai_blocked, "approved_by_person": len(queue),
                      "applied": res["applied"], "blocked_because_item_changed": res["conflicts"],
                      "applied_again_on_second_run": conn.execute("SELECT COUNT(*) FROM approvals WHERE status='applied'").fetchone()[0] - applied_before,
                      "audit_log_rows": conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]}


# ------------------------------------------------------------------ 10. note classifier v1 vs v2
def scenario_note_versions():
    """Same data, two versions of the note classifier. Plus unseen notes written before the fix."""
    holdout = json.load(open(os.path.join(ROOT, "tests", "holdout_notes.json")))["notes"]
    out = {}
    for v in (1, 2):
        key, conn = fresh_data()
        run_all(conn, ai=AIClient(mode="mock", note_version=v))
        seeded = {(e["client_id"], e["workflow"], e["entity_id"], e["error_type"]) for e in key["errors"]}
        f = {x for x in detected(conn) if x[1] == "orders"}
        ai = AIClient(mode="mock", note_version=v)
        correct = sum(json.loads(ai.classify_note(n["note"]))["label"] == n["label"] for n in holdout)
        out[f"v{v}"] = {"orders_caught": len(seeded & f), "orders_seeded": sum(1 for s in seeded if s[1] == "orders"),
                        "false_alarms": len(f - seeded), "unseen_notes_correct": f"{correct}/{len(holdout)}"}
    R["note_versions"] = out


def write_markdown():
    b = R["baseline"]
    L = ["# Test results", "",
         f"Generated {datetime.now():%Y-%m-%d %H:%M} by `python tests/run_scenarios.py` on simulated data "
         f"({b['volume']['stores']} test stores, {b['volume']['products']} products, {b['volume']['promos']} planned promos, "
         f"{b['volume']['stock_lines']} stock lines, {b['volume']['orders']} orders). AI mode: offline stand-in (mock).", "",
         "## Detection of planted errors", "",
         "| Workflow | Errors planted | Caught | False alarms | Valid edge cases (decoys) | Decoys wrongly flagged |",
         "|---|---|---|---|---|---|"]
    for r in b["detection"]:
        L.append(f"| {r['workflow']} | {r['seeded']} | {r['caught']} | {r['false_alarms']} | {r['decoys']} | {r['decoys_flagged']} |")
    tot = lambda k: sum(r[k] for r in b["detection"])
    L += [f"| **Total** | **{tot('seeded')}** | **{tot('caught')}** | **{tot('false_alarms')}** | **{tot('decoys')}** | **{tot('decoys_flagged')}** |", "",
          f"- Stock mismatches explained with the correct cause: {b['stock_explained_correctly']}",
          f"- AI category suggestions matching the true category: {b['ai_category_suggestions_correct']} (offline stand-in, not real AI)",
          f"- Average seconds per run (one store, laptop): {b['seconds_per_run']}", "",
          "## Reliability scenarios", "", "| Scenario | What we did | Result |", "|---|---|---|"]
    d, s, rl, o, c, ai, i, ap = (R[k] for k in ("duplicates", "stale", "rate_limit", "outage", "crash", "bad_ai", "isolation", "approvals"))
    L += [f"| Duplicate events | Re-sent every event a second time ({d['events_replayed']} events) | New records created: {sum(d['new_records_created'].values())} |",
          f"| Stale data | Warehouse sheet made 10h old (limit 6h) | {s['items_skipped_as_stale']} items skipped, {s['proposals_created']} stock changes proposed |",
          f"| Rate limits + blips | 25% of store calls got 429, 5% got 503 ({rl['store_calls']} calls) | {rl['retries']} retries, {rl['dead_lettered']} parked in dead letters, {rl['open_dead_letters_after_replay']} left after replay; final results identical to clean run: {rl['final_results_match_clean_run']} |",
          f"| Lasting outage | {o['items_unreachable']} products unreachable | {o['dead_lettered']} dead-lettered, {o['recovered_on_replay']} recovered on replay, {o['lost']} lost; results identical: {o['final_results_match_clean_run']} |",
          f"| Crash mid-run | Killed the order run after 800 of 1,700 orders, then resumed | {c['skipped_on_resume_as_already_done']} skipped as done, {c['orders_processed_twice']} processed twice; results identical: {c['final_results_match_clean_run']} |",
          f"| Bad AI output | ~30% of AI answers corrupted (not JSON, made-up values) | {ai['rejected_by_validation']} rejected, {ai['invalid_suggestions_reaching_approval_queue']} invalid suggestions reached the queue, {ai['orders_sent_to_manual_review_instead']} order notes sent to a person instead |",
          f"| Client separation | Injected {i['foreign_items_injected']} items from another store into a run | {i['blocked']} blocked; cross-client rows in database: {i['cross_client_rows_in_database']} |",
          f"| Approval controls | AI tried to approve; 10 approved by a person, 1 item edited before apply | AI could approve: {ap['ai_can_approve']}; applied {ap['applied']}, blocked {ap['blocked_because_item_changed']} (item changed); double-applied: {ap['applied_again_on_second_run']} |",
          "", "## Order-note classifier: before and after the fix", "",
          "v1 read \"Don't cancel please, I paid by PayNow\" as a cancellation request. v2 adds negation handling. "
          "The unseen notes (`tests/holdout_notes.json`) were written before the fix and were not used to tune it.", "",
          "| Version | Order errors caught | False alarms | Unseen notes classified correctly |", "|---|---|---|---|"]
    for v, n in R["note_versions"].items():
        L.append(f"| {v} | {n['orders_caught']} of {n['orders_seeded']} | {n['false_alarms']} | {n['unseen_notes_correct']} |")
    L += ["", "The keyword stand-in fixes the known failure but still does poorly on unseen wording. "
          "That is the case for using a real language model here, measured on real anonymised notes, "
          "with low-confidence or invalid answers sent to a person.",
          "", "## Missed errors and false alarms (for review)", ""]
    for r in b["detection"]:
        if r["missed"] or r["false_alarm_examples"]:
            L.append(f"- {r['workflow']}: missed {r['missed'][:5]}; false alarm examples {r['false_alarm_examples']}")
    open(os.path.join(ROOT, "results", "results.md"), "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    t0 = time.time()
    conn = scenario_baseline(); print("baseline done")
    baseline_found = detected(conn)
    scenario_duplicates(conn); print("duplicates done")
    scenario_stale(); print("stale done")
    scenario_rate_limit(baseline_found); print("rate limit done")
    scenario_outage(baseline_found); print("outage done")
    scenario_crash(baseline_found); print("crash done")
    scenario_bad_ai(); print("bad AI done")
    scenario_isolation(); print("isolation done")
    scenario_approvals(); print("approvals done")
    scenario_note_versions(); print("note classifier versions done")
    json.dump(R, open(os.path.join(ROOT, "results", "results.json"), "w"), indent=1, default=str)
    write_markdown()
    print(f"All scenarios finished in {time.time() - t0:.0f}s -> results/results.md")
