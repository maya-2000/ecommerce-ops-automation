# Test results

Generated 2026-12-17 13:17 by `python tests/run_scenarios.py` on simulated data (3 test stores, 1200 products, 357 planned promos, 1200 stock lines, 5100 orders). AI mode: offline stand-in (mock).

## Detection of planted errors

| Workflow | Errors planted | Caught | False alarms | Valid edge cases (decoys) | Decoys wrongly flagged |
|---|---|---|---|---|---|
| products | 120 | 120 | 0 | 45 | 0 |
| promos | 72 | 72 | 0 | 15 | 0 |
| stock | 81 | 81 | 0 | 45 | 0 |
| orders | 647 | 647 | 0 | 200 | 0 |
| **Total** | **920** | **920** | **0** | **305** | **0** |

- Stock mismatches explained with the correct cause: 72/72
- AI category suggestions matching the true category: 24/24 (offline stand-in, not real AI)
- Average seconds per run (one store, laptop): {'products': 0.26, 'promos': 0.09, 'stock': 0.26, 'orders': 1.21}

## Reliability scenarios

| Scenario | What we did | Result |
|---|---|---|
| Duplicate events | Re-sent every event a second time (7857 events) | New records created: 0 |
| Stale data | Warehouse sheet made 10h old (limit 6h) | 400 items skipped, 0 stock changes proposed |
| Rate limits + blips | 25% of store calls got 429, 5% got 503 (11098 calls) | 3230 retries, 59 parked in dead letters, 0 left after replay; final results identical to clean run: True |
| Lasting outage | 25 products unreachable | 25 dead-lettered, 25 recovered on replay, 0 lost; results identical: True |
| Crash mid-run | Killed the order run after 800 of 1,700 orders, then resumed | 800 skipped as done, 0 processed twice; results identical: True |
| Bad AI output | ~30% of AI answers corrupted (not JSON, made-up values) | 168 rejected, 0 invalid suggestions reached the queue, 156 order notes sent to a person instead |
| Client separation | Injected 5 items from another store into a run | 5 blocked; cross-client rows in database: 0 |
| Approval controls | AI tried to approve; 10 approved by a person, 1 item edited before apply | AI could approve: False; applied 9, blocked 1 (item changed); double-applied: 0 |

## Order-note classifier: before and after the fix

v1 read "Don't cancel please, I paid by PayNow" as a cancellation request. v2 adds negation handling. The unseen notes (`tests/holdout_notes.json`) were written before the fix and were not used to tune it.

| Version | Order errors caught | False alarms | Unseen notes classified correctly |
|---|---|---|---|
| v1 | 647 of 647 | 20 | 11/24 |
| v2 | 647 of 647 | 0 | 14/24 |

The keyword stand-in fixes the known failure but still does poorly on unseen wording. That is the case for using a real language model here, measured on real anonymised notes, with low-confidence or invalid answers sent to a person.

## Missed errors and false alarms (for review)

