# Operator runbook

One page for the person running these workflows day to day.

## What runs, and what it does

| Workflow | Command | What you get |
|---|---|---|
| Product data check | `python -m ops.cli run products --client <store>` | Listing problems, plus AI fix suggestions waiting for approval |
| Promotion validation | `python -m ops.cli run promos --client <store>` | Each planned promo cleared, flagged or blocked |
| Stock reconciliation | `python -m ops.cli run stock --client <store>` | Each mismatch explained, plus a proposed correction waiting for approval |
| Order exception routing | `python -m ops.cli run orders --client <store>` | Problem orders routed to the right team |

Run everything for every store with `python -m ops.cli run all --client all`.
Stores: `urban_threads`, `homenest`, `glowlab`.

## Every morning

1. Read the summary: `python -m ops.cli summary`
2. Clear the approval queue (below).
3. If the summary shows dead letters or an interrupted run, follow "When something fails".

## Approving changes

Nothing changes in a store until a named person approves it.

```bash
python -m ops.cli approvals --client glowlab              # see what is waiting
python -m ops.cli approve 12 --client glowlab --by maya   # approve item 12
python -m ops.cli reject 13 --client glowlab --by maya    # reject item 13
python -m ops.cli apply --client glowlab                  # apply everything approved
```

Before approving, check: does the new title still describe the product? Is the category right?
Does the stock figure match what the warehouse team expects?

If `apply` reports a **conflict**, the item was edited after the suggestion was made. Nothing was
changed. Re-run the workflow to get a fresh suggestion.

## When something fails

| You see | What it means | What to do |
|---|---|---|
| Dead letters in the summary | Items failed after 4 attempts (store busy or down) | Once the store is back, run `python -m ops.cli replay --client <store>`. Items already done are skipped automatically. |
| "Interrupted runs to resume" | A run stopped halfway | Run `python -m ops.cli run <workflow> --client <store> --resume <run_id>`. It continues from where it stopped. |
| Stock items skipped as stale | The warehouse sheet is older than the store's limit | Ask the warehouse team for a fresh export, then re-run the stock workflow. No stock was changed. |
| Orders in `manual_review` | AI could not give a valid answer for a customer note | Read the note yourself and route it. |
| A promo blocked | It breaks a pricing rule | Send it back to the marketing team with the reason shown. Do not launch it. |

## Changing a rule

Edit `config/clients.json` (for example `max_discount_pct` or `min_margin_pct` for a store).
No code changes are needed. Run `python tests/run_scenarios.py` and
`python tests/check_results.py` afterwards to confirm everything still holds.

## Who did what

Every check, AI suggestion, approval and change is in the `audit_log` table in `data/ops.db`,
with the time and who or what did it (`rule`, `ai:mock`, `ai:claude`, `human:<name>`, `system`).
