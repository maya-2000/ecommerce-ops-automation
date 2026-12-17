# Case study: AI-assisted ecommerce operations with reliability controls

*Maya Sukumar. Portfolio project on simulated data. Not a production system.*

## Business problem

A small operator runs three online stores: fashion, home and living, and beauty. Every day the
operations team checks listings, promotions, stock and problem orders by hand, and preventable
mistakes still get through:

- Listings go live with no image, a price of 0, a wrong category or no shipping weight.
- Promotions are set up with a discount above policy, an end date before the start date, or a sale price below the margin floor.
- Store stock drifts from the warehouse sheet, so the store oversells items that do not exist or hides items that do.
- Problem orders, such as an incomplete address or a customer asking to cancel, wait too long because nobody sees them.

The goal was not just to automate these checks, but to automate them safely. An automation
that double-processes an order, acts on yesterday's stock count or lets an AI change a price
creates new problems.

## Workflow architecture

Four workflows share one reliability layer:

1. **Product data check.** Fixed rules check every listing. AI suggests a shorter title or a valid category, and the suggestion waits for human approval. AI is never allowed to invent a price, image or weight.
2. **Promotion validation.** Fixed rules block or flag risky promotions before launch. No AI is used, because discount limits and margin floors are exact rules.
3. **Stock reconciliation.** Every SKU in the store is compared with the warehouse sheet. Each mismatch is explained in plain English (oversell risk, hidden stock, undercount) and a correction is proposed for approval.
4. **Order exception routing.** Rules catch address, payment and stock problems. AI classifies only the free-text customer notes. Each exception is routed to logistics, payments, inventory or customer service.

Business thresholds (maximum discount, margin floor, title length, how old data may be, routing)
live in one configuration file per store, so an operations lead can change them without touching
the workflows. The store is a mock API with Shopify-style fields that can be told to fail on
purpose, which is what makes the failure testing possible.

## My contribution

I designed the solution and built it with AI-assisted coding (Claude Code). My decisions were:
which problems to automate; the rules and thresholds for each store; where AI is allowed and where
it is not; that every sensitive change needs a named person's approval and is re-checked before it
is applied; which failures to test; and the honesty rules for reporting results. I verified the
results and can explain every rule and control.

## Operating volume (simulated)

All volume is simulated. The data generator creates 3 test stores with 1,200 products, 357
planned promotions, 1,200 stock lines and 5,100 orders. It plants 920 known errors and 305 valid
edge cases that look suspicious but are correct, such as a title exactly at the length limit or a
promotion that starts the day after another one ends. An answer key records every planted error,
so detection is measured rather than assumed.

## Failure handling and recovery

| Risk | Control |
|---|---|
| The same event arrives twice | Each event has a unique key and the database refuses a second copy |
| Data is out of date | Data older than a per-store limit is skipped, not acted on |
| The store is busy or down | Retries with growing waits, then a dead letter list so failed items are kept and replayed later |
| A run stops halfway | Progress is saved after every item; the run resumes without redoing or skipping work |
| AI gives a wrong or badly formatted answer | Output must be valid JSON and pass fixed rules, otherwise it is rejected and a person decides |
| AI or a script tries to make a change | Only a named person can approve; the change is re-checked just before it is applied |
| One client's data leaks into another's run | Every item is checked against the client running; foreign items are blocked |
| Nobody notices a problem | A daily summary lists runs, failures, pending approvals and open exceptions by team |

## Measured results

Every number comes from `tests/run_scenarios.py`. GitHub runs these tests on every change and
checks 10 reliability guarantees automatically.

- 920 of 920 planted errors caught, and 0 of 305 valid edge cases wrongly flagged.
- Every one of 7,857 events sent a second time: 0 duplicate records.
- 25% of store calls rate limited and 5% failing: 3,230 retries, 59 items parked, all recovered, results identical to a clean run.
- Run stopped at order 800 of 1,700 and resumed: 0 orders processed twice.
- 30% of AI answers corrupted on purpose: 168 rejected, 0 invalid suggestions reached the approval queue.
- Another store's items injected into a run: all blocked, 0 cross-store records.

The first version had 20 false alarms. The customer note "Don't cancel please, I paid by PayNow"
was read as a cancellation request. I added negation handling and false alarms fell to 0. To check
the fix was not just tuned to that one sentence, I wrote 24 new notes before making the change.
On those, accuracy only moved from 11 to 14 out of 24. My conclusion: a keyword approach fixes
known cases but does not handle new wording well, which is exactly where a real language model
belongs, with invalid or uncertain answers sent to a person.

Two honest limits: the errors were planted from the same specification as the rules, so a full
catch rate is expected; and the AI step in these tests is an offline stand-in, so the numbers say
nothing about real model accuracy.

## What I would do in production

- Connect to the real store API (for example Shopify) and the real warehouse system, using the same field names.
- Measure a real language model on a sample of real, anonymised order notes before relying on it, and track its accuracy weekly.
- Replace the command-line approval step with an approval form or Slack buttons, and send the daily summary to the team channel.
- Move from SQLite to a shared database and run the workflows on a schedule.
- Track time to resolution for each exception type and review the rules with the operations team monthly.
