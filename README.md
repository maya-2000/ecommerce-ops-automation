# Ecommerce Ops Automation

[![reliability-tests](https://github.com/maya-2000/ecommerce-ops-automation/actions/workflows/tests.yml/badge.svg)](https://github.com/maya-2000/ecommerce-ops-automation/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Data](https://img.shields.io/badge/data-simulated-lightgrey)

Four AI-assisted operations workflows for a multi-store ecommerce operator, built so that
automation is **safe to trust**: no duplicate actions, no acting on stale data, nothing lost when
the store goes down, and no AI change without a person's approval.

> **Portfolio demo on simulated data.** The three stores, all products, promotions, orders and
> errors are fake. It is not a live production system, and no real customer data is used.

## At a glance

| | |
|---|---|
| **Problem** | Ops teams check listings, promotions, stock and problem orders by hand, and preventable mistakes still reach customers |
| **What it does** | Checks every listing, blocks risky promotions before launch, reconciles store stock with the warehouse, and routes problem orders to the right team |
| **Where AI is used** | Only where input is messy (rewriting titles, reading customer notes). AI suggests; a named person approves |
| **Scale tested** | 3 stores, 1,200 products, 357 promotions, 5,100 orders, 920 planted errors (all simulated) |
| **Key results** | 920 of 920 errors caught, 0 false alarms; 0 duplicates across 7,857 replayed events; full recovery from outages and a mid-run crash; 0 bad AI suggestions reached approval |
| **Proof** | 10 reliability guarantees checked automatically by GitHub on every change (badge above) |

**Read more:** [Case study](docs/case-study.md) · [Operator runbook](docs/runbook.md) · [Full test results](results/results.md)

## The business problem

A small operator runs three online stores (fashion, home and living, beauty). The operations
team spends hours on manual checks and still makes preventable mistakes:

1. Product listings go live with missing or wrong data (no image, price of 0, wrong category, missing weight, title too long)
2. Promotions are set up wrongly (discount above the limit, end date before start date, sale price below the margin floor, overlapping promos)
3. Store stock drifts from the warehouse sheet, causing overselling or hidden stock
4. Problem orders (incomplete address, flagged payment, out of stock after purchase, customer notes asking to cancel or change address) sit unnoticed

## How it works

```mermaid
flowchart LR
    subgraph Sources
      S[Mock store API<br/>products, stock, orders]
      W[Warehouse stock sheet]
      P[Promotion plan]
    end
    subgraph Workflows
      W1[1. Product data check]
      W2[2. Promotion validation]
      W3[3. Stock reconciliation]
      W4[4. Order exception routing]
    end
    R[[Shared reliability layer<br/>client check, duplicate check,<br/>stale check, retries, dead letters,<br/>checkpoints, audit log]]
    AI[AI suggestions<br/>validated against fixed rules]
    Q[Human approval queue]
    T[Team queues<br/>logistics, payments,<br/>inventory, customer service]
    M[Daily summary]

    S --> W1 & W3 & W4
    W --> W3
    P --> W2
    W1 & W2 & W3 & W4 --- R
    W1 -. title and category only .-> AI
    W4 -. free-text notes only .-> AI
    AI --> Q
    W3 --> Q
    Q -->|approved by a named person,<br/>re-checked before apply| S
    W4 --> T
    R --> M
```

| Workflow | What it checks | Where AI is used |
|---|---|---|
| Product data check | Missing image, invalid price, invalid category, missing weight, title too long | Suggests a shorter title or a valid category. Never invents prices, images or weights. |
| Promotion validation | Over max discount, end before start, below margin floor, overlapping promos | Not used. Fixed rules are exact and safer. |
| Stock reconciliation | Store stock vs warehouse sheet for every SKU | Not used. Each mismatch gets a plain-English explanation and a proposed correction for approval. |
| Order exception routing | Incomplete address, flagged payment, out of stock after purchase, customer notes | Classifies free-text customer notes only. Bad AI output goes to a person. |

### Reliability controls

| Control | How it works |
|---|---|
| No duplicate actions | Every event has a unique key; the database refuses a second copy |
| Stale data | Data older than a per-store limit (e.g. warehouse sheet over 6 hours old) is skipped, not acted on |
| Rate limits and outages | Retries with growing waits, then a dead letter list so failed items are kept and can be replayed |
| Crash recovery | Progress is saved after every item; an interrupted run resumes without redoing or skipping work |
| Audit trail | Every check, AI suggestion, approval and change is logged with time and who or what did it |
| AI suggestion vs action | AI output must be valid JSON and pass fixed rules; only a named person can approve; changes are re-checked just before being applied |
| Client separation | The same workflows serve all stores through `config/clients.json`; one store's data cannot enter another store's run |
| Monitoring | Daily summary of runs, failures, pending approvals and open exceptions by team |

## Test results

From `python tests/run_scenarios.py` on 3 simulated stores (1,200 products, 357 planned promotions,
1,200 stock lines, 5,100 orders), with 920 errors planted on purpose plus 305 valid edge cases
that look suspicious but are correct. Full table: [results/results.md](results/results.md).

| Test | Result |
|---|---|
| Planted errors caught | 920 of 920 |
| Valid edge cases wrongly flagged | 0 of 305 |
| False alarms | 0 (down from 20 in v1, see below) |
| Every event (7,857) sent a second time | 0 duplicate records |
| 25% rate limiting and 5% outages | 3,230 retries, 59 items dead-lettered, all recovered, results identical to a clean run |
| Run stopped at order 800 of 1,700, then resumed | 0 processed twice, 0 skipped |
| 30% of AI answers corrupted on purpose | 168 rejected, 0 invalid suggestions reached the approval queue |
| Another store's items injected into a run | All blocked, 0 cross-store records |
| AI attempting to approve a change | Blocked |

**Reading these honestly:** the errors were planted from the same specification the rules were
written from, so a full catch rate is expected. The stronger evidence is the reliability results.
The tests use an offline stand-in for the AI step so that bad output can be injected on purpose;
these numbers say nothing about real model accuracy.

**One improvement, measured.** Version 1 read "Don't cancel please, I paid by PayNow" as a
cancellation request (20 false alarms). Version 2 handles negation, and false alarms fell to 0.
To check the fix was not just tuned to one sentence, 24 new notes were written before the change
([tests/holdout_notes.json](tests/holdout_notes.json)): accuracy only rose from 11 to 14 of 24.
Keyword rules fix known cases but not new wording, which is where a real language model belongs,
with invalid answers sent to a person.

## Run it yourself

Requires Python 3.10 or newer. No packages to install.

```bash
python scripts/generate_data.py          # create 3 fake stores with planted errors
python -m ops.cli run all --client all   # run all 4 workflows
python -m ops.cli summary                # daily monitoring summary
python -m ops.cli approvals --client glowlab
python -m ops.cli approve 1 --client glowlab --by yourname
python -m ops.cli apply --client glowlab
python tests/run_scenarios.py            # every test scenario -> results/results.md
python tests/check_results.py            # confirm the 10 reliability guarantees hold
```

### Measure a real AI model

The tests above use an offline stand-in for the AI step. To measure a real model side by side:

```bash
# Free, on your own computer: install Ollama from https://ollama.com, then
ollama pull llama3.2:3b
python tests/run_real_ai.py --mode ollama      # -> results/real_ai_results.md

# Or with Claude: put ANTHROPIC_API_KEY in .env (copy .env.example), then
python tests/run_real_ai.py --mode claude
```

Repeated notes are sent to the model only once, so a full run is about 100 model calls.
Keys stay in `.env`, which is never committed.

## Project layout

```
config/clients.json      per-store business rules (thresholds, categories, routing)
ops/reliability.py       the shared safety layer used by every workflow
ops/workflows.py         the four workflows
ops/rules.py             the fixed business rules
ops/ai.py                AI suggestions + strict validation (offline stand-in or real Claude)
ops/approvals.py         human approval and safe apply
ops/monitor.py           daily summary
ops/store.py             mock store API (Shopify-style fields) with failure injection
scripts/generate_data.py fake data + answer key of planted errors
tests/run_scenarios.py   failure scenarios and the results table
tests/check_results.py   the 10 guarantees, checked on every push
tests/holdout_notes.json unseen customer notes for honest classifier testing
docs/case-study.md       the full write-up
docs/runbook.md          one-page guide for the operator
```

## Limitations and what I would do in production

- The store is a mock so failures can be caused on demand; production would connect to a real store API (e.g. Shopify) using the same field names.
- SQLite keeps the demo simple; production would use a shared database such as Postgres.
- Scheduling and the approval screen are command line here; production would use a scheduler and a simple approval form or Slack buttons.
- Real AI accuracy should be measured on real, anonymised order notes before relying on it.

## About

Built by Maya Sukumar as a portfolio project, with AI-assisted development (Claude Code).
I designed the business rules, thresholds, failure scenarios, approval policy and where AI is
and is not allowed, and verified the results.
