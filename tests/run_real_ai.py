"""
Measure a REAL language model on the AI steps, next to the keyword stand-in.

    python tests/run_real_ai.py --mode ollama     (free, runs on your own computer)
    python tests/run_real_ai.py --mode claude     (needs ANTHROPIC_API_KEY in .env)

It runs the full pipeline on fresh simulated data with the real model doing the
AI steps, plus the 24 unseen notes in tests/holdout_notes.json, and writes
results/real_ai_results.md. Every number comes from this run.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))

from ops.ai import AIClient, NOTE_LABELS          # noqa: E402
from ops.cli import load_clients, load_env       # noqa: E402
from run_scenarios import detected, fresh_data, run_all  # noqa: E402


def score_holdout(ai):
    notes = json.load(open(os.path.join(ROOT, "tests", "holdout_notes.json")))["notes"]
    rows = []
    for n in notes:
        label, problem = ai.validate_note_label(ai.classify_note(n["note"]))
        rows.append({"note": n["note"], "expected": n["label"], "got": label or f"rejected ({problem})"})
    return rows


def pipeline(ai):
    """Full run on fresh data with this AI. Returns order and product numbers."""
    key, conn = fresh_data()
    stats, _ = run_all(conn, ai=ai)
    seeded = {(e["client_id"], e["workflow"], e["entity_id"], e["error_type"]) for e in key["errors"]}
    orders_found = {x for x in detected(conn) if x[1] == "orders"}
    note_errors = {(e["client_id"], "orders", e["entity_id"], e["error_type"]) for e in key["errors"]
                   if e.get("source") == "note"}
    cfg = load_clients()
    proposals = conn.execute("SELECT client_id, entity_id, field, proposed_value FROM approvals "
                             "WHERE workflow='products'").fetchall()
    cats = [p for p in proposals if p["field"] == "category"]
    titles = [p for p in proposals if p["field"] == "title"]
    return {
        "note_errors_caught": f"{len(note_errors & orders_found)} of {len(note_errors)}",
        "order_false_alarms": len({x for x in orders_found if x[3] != "manual_review"} - seeded),
        "sent_to_manual_review": sum(1 for x in orders_found if x[3] == "manual_review"),
        "ai_answers_rejected": sum(s.get("ai_rejected", 0) for s in stats.values()),
        "category_suggestions_correct": f"{sum(key['true_category'][p['entity_id']] == p['proposed_value'] for p in cats)} of {len(cats)}",
        "title_suggestions_valid": f"{sum(0 < len(p['proposed_value']) <= cfg[p['client_id']]['max_title_len'] for p in titles)} of {len(titles)}",
        "model_calls": ai.calls,
    }


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["ollama", "claude"], required=True)
    a = ap.parse_args()

    stand_in = AIClient(mode="mock")
    real = AIClient(mode=a.mode)
    print(f"Real model: {a.mode} / {real.model}")
    t0 = time.time()
    h_mock, h_real = score_holdout(stand_in), score_holdout(real)
    print("unseen notes done")
    p_mock, p_real = pipeline(AIClient(mode="mock")), pipeline(real)
    secs = time.time() - t0
    print("pipeline done")

    ok = lambda rows: f"{sum(r['expected'] == r['got'] for r in rows)}/{len(rows)}"
    L = ["# Real AI results", "",
         f"Generated {datetime.now():%Y-%m-%d %H:%M} by `python tests/run_real_ai.py --mode {a.mode}`. "
         f"Real model: **{real.model}** ({'free open-source model, run locally with Ollama' if a.mode == 'ollama' else 'Claude API'}). "
         f"Simulated data only. Total time {secs:.0f}s.", "",
         "| Measure | Keyword stand-in | Real model |", "|---|---|---|",
         f"| Unseen customer notes classified correctly | {ok(h_mock)} | {ok(h_real)} |"]
    for k, label in [("note_errors_caught", "Customer-note problems caught (generated data)"),
                     ("order_false_alarms", "Order false alarms"),
                     ("sent_to_manual_review", "Notes sent to a person (invalid AI answer)"),
                     ("ai_answers_rejected", "AI answers rejected by validation"),
                     ("category_suggestions_correct", "Category suggestions matching the true category"),
                     ("title_suggestions_valid", "Title suggestions within the length limit"),
                     ("model_calls", "Model calls (repeated notes sent once)")]:
        L.append(f"| {label} | {p_mock[k]} | {p_real[k]} |")
    L += ["", "## Unseen notes, one by one", "", "| Note | Correct label | Stand-in | Real model |", "|---|---|---|---|"]
    for m, r in zip(h_mock, h_real):
        mark = lambda g: g if g == m["expected"] else f"**{g}**"
        L.append(f"| {m['note']} | {m['expected']} | {mark(m['got'])} | {mark(r['got'])} |")
    L += ["", "Bold = wrong. Labels were written before any model was run. "
          "The generated notes repeat a small set of sentences, so the unseen notes are the fairer test."]
    out = os.path.join(ROOT, "results", "real_ai_results.md")
    open(out, "w").write("\n".join(L) + "\n")
    print("\n".join(L[:14]))
    print(f"\nSaved to {out}")


if __name__ == "__main__":
    main()
