"""
The guarantees this project promises, checked automatically after every change.
Runs after tests/run_scenarios.py (GitHub runs both on every push).
If any promise is broken, this script fails and GitHub shows a red cross.
"""
import json
import os
import sys

R = json.load(open(os.path.join(os.path.dirname(__file__), "..", "results", "results.json")))

CHECKS = [
    ("Every planted error is caught",
     all(r["caught"] == r["seeded"] for r in R["baseline"]["detection"])),
    ("No valid edge case is wrongly flagged",
     all(r["decoys_flagged"] == 0 for r in R["baseline"]["detection"])),
    ("Replaying every event creates no duplicate records",
     sum(R["duplicates"]["new_records_created"].values()) == 0),
    ("Stale warehouse data never produces a stock change",
     R["stale"]["proposals_created"] == 0 and R["stale"]["items_skipped_as_stale"] > 0),
    ("Rate limits: nothing is lost and results match a clean run",
     R["rate_limit"]["open_dead_letters_after_replay"] == 0 and R["rate_limit"]["final_results_match_clean_run"]),
    ("Outage: every parked item is recovered",
     R["outage"]["lost"] == 0 and R["outage"]["final_results_match_clean_run"]),
    ("Crash: resumed run processes nothing twice",
     R["crash"]["orders_processed_twice"] == 0 and R["crash"]["final_results_match_clean_run"]),
    ("Bad AI output never reaches the approval queue",
     R["bad_ai"]["invalid_suggestions_reaching_approval_queue"] == 0),
    ("No data crosses between client stores",
     R["isolation"]["cross_client_rows_in_database"] == 0
     and R["isolation"]["blocked"] == R["isolation"]["foreign_items_injected"]),
    ("AI cannot approve; changed items are not overwritten; nothing is applied twice",
     not R["approvals"]["ai_can_approve"] and R["approvals"]["blocked_because_item_changed"] == 1
     and R["approvals"]["applied_again_on_second_run"] == 0),
]

failed = 0
for name, ok in CHECKS:
    print(("PASS  " if ok else "FAIL  ") + name)
    failed += not ok
print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} guarantees hold")
sys.exit(1 if failed else 0)
