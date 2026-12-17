"""
The reliability layer shared by all four workflows.

run_items() is the heart of the project. For every item it:
  1. checks the item belongs to this client          (multi-client separation)
  2. skips it if this exact event was already handled (no duplicate actions)
  3. skips it if its data is too old                  (stale data check)
  4. calls the store with retries + backoff           (rate limits and outages)
  5. moves it to the dead letter list if it still fails (nothing silently lost)
  6. saves the result AND marks it done in ONE database transaction,
     then moves the checkpoint forward                (partial failure recovery)
  7. writes to the audit log at each step             (audit trail)
"""
import json
import os
import random
import time
import uuid
from dataclasses import dataclass, field

from ops.db import audit, now_iso
from ops.store import RateLimited, StoreUnavailable

RETRY_BASE_SECONDS = float(os.environ.get("RETRY_BASE_SECONDS", "0.5"))
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "4"))


class RetryExhausted(Exception):
    def __init__(self, last_error, attempts):
        super().__init__(f"{last_error} (after {attempts} attempts)")
        self.attempts = attempts


class SimulatedCrash(Exception):
    """Used only by tests: pretends the laptop/server died in the middle of a run."""


def with_retry(fn, on_retry=None, attempts=MAX_ATTEMPTS, base=None):
    """Call fn(). If the store says 'slow down' or 'unavailable', wait and try again.
    Waits grow each time (0.5s, 1s, 2s...) plus a little randomness ("jitter") so
    many workers don't all retry at the same instant. Other errors are NOT retried,
    because retrying a bug just repeats the bug."""
    base = RETRY_BASE_SECONDS if base is None else base
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except (RateLimited, StoreUnavailable) as e:
            if attempt == attempts:
                raise RetryExhausted(e, attempt)
            if on_retry:
                on_retry(e, attempt)
            time.sleep(base * (2 ** (attempt - 1)) * (1 + random.random() * 0.25))


@dataclass
class Ctx:
    """Everything one run needs, for ONE client."""
    client_id: str
    config: dict
    conn: object
    store: object
    ai: object = None
    run_id: str = None
    stats: dict = field(default_factory=dict)

    def bump(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n


def start_run(ctx, workflow, total, resume_run_id=None):
    if resume_run_id:
        row = ctx.conn.execute("SELECT * FROM runs WHERE run_id=? AND client_id=?",
                               (resume_run_id, ctx.client_id)).fetchone()
        if not row:
            raise ValueError(f"No run {resume_run_id} for client {ctx.client_id}")
        ctx.run_id = resume_run_id
        ctx.stats = json.loads(row["stats"] or "{}")
        audit(ctx.conn, ctx.client_id, "system", "run_resumed", detail={"from_index": row["next_index"]}, run_id=ctx.run_id)
    else:
        ctx.run_id = f"{workflow}-{ctx.client_id}-{uuid.uuid4().hex[:8]}"
        ctx.stats = {}
        ctx.conn.execute("INSERT INTO runs (run_id, client_id, workflow, status, total_items, started_at) VALUES (?,?,?,?,?,?)",
                         (ctx.run_id, ctx.client_id, workflow, "running", total, now_iso()))
        audit(ctx.conn, ctx.client_id, "system", "run_started", detail={"workflow": workflow, "items": total}, run_id=ctx.run_id)
    ctx.conn.commit()


def run_items(ctx, workflow, items, key_fn, handle, stale_fn=None, crash_after=None, resume_run_id=None):
    """Process a list of items safely. handle(ctx, item) does the real work for one item."""
    start_run(ctx, workflow, len(items), resume_run_id)
    done_this_call = 0
    for index, item in enumerate(items):
        entity_id = item.get("id") or item.get("sku")

        # 1. Multi-client separation: refuse any item that is not this client's.
        if item.get("client_id") != ctx.client_id:
            ctx.bump("isolation_blocked")
            audit(ctx.conn, ctx.client_id, "system", "isolation_blocked", entity_id,
                  {"item_client": item.get("client_id")}, ctx.run_id)
            continue

        # 2. Idempotency: has this exact event been handled before?
        key = key_fn(item)
        seen = ctx.conn.execute("SELECT run_id FROM processed WHERE client_id=? AND workflow=? AND event_key=?",
                                (ctx.client_id, workflow, key)).fetchone()
        if seen:
            ctx.bump("resumed_skipped" if seen["run_id"] == ctx.run_id else "duplicates_skipped")
            continue

        # 3. Stale data: never act on old information. Not marked done, so it is
        #    checked again next time, when fresher data has arrived.
        reason = stale_fn(ctx, item) if stale_fn else None
        if reason:
            ctx.bump("stale_skipped")
            audit(ctx.conn, ctx.client_id, "system", "skipped_stale", entity_id, {"reason": reason}, ctx.run_id)
            ctx.conn.commit()
            continue

        # 4 + 5. Do the work, with retries; park it in the dead letter list if it keeps failing.
        try:
            handle(ctx, item)
        except RetryExhausted as e:
            ctx.conn.rollback()
            _dead_letter(ctx, workflow, item, str(e), e.attempts)
            continue
        except SimulatedCrash:
            raise
        except Exception as e:  # unexpected problem with this item: park it, keep going
            ctx.conn.rollback()
            _dead_letter(ctx, workflow, item, f"{type(e).__name__}: {e}", 1)
            continue

        # 6. Mark done + move checkpoint, in the SAME transaction as the results.
        ctx.conn.execute("INSERT INTO processed (client_id, workflow, event_key, run_id, processed_at) VALUES (?,?,?,?,?)",
                         (ctx.client_id, workflow, key, ctx.run_id, now_iso()))
        ctx.bump("processed")
        ctx.conn.execute("UPDATE runs SET next_index=?, stats=? WHERE run_id=?",
                         (index + 1, json.dumps(ctx.stats), ctx.run_id))
        ctx.conn.commit()
        done_this_call += 1
        if crash_after and done_this_call == crash_after:
            raise SimulatedCrash(f"simulated crash after {done_this_call} items")

    ctx.conn.execute("UPDATE runs SET status='completed', finished_at=?, stats=? WHERE run_id=?",
                     (now_iso(), json.dumps(ctx.stats), ctx.run_id))
    audit(ctx.conn, ctx.client_id, "system", "run_completed", detail=ctx.stats, run_id=ctx.run_id)
    ctx.conn.commit()
    return ctx.stats


def _dead_letter(ctx, workflow, item, error, attempts):
    ctx.bump("dead_lettered")
    entity_id = item.get("id") or item.get("sku")
    ctx.conn.execute(
        "INSERT INTO dead_letters (client_id, workflow, run_id, entity_id, payload, error, attempts, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (ctx.client_id, workflow, ctx.run_id, entity_id, json.dumps(item, default=str), error, attempts, now_iso()))
    audit(ctx.conn, ctx.client_id, "system", "dead_lettered", entity_id, {"error": error}, ctx.run_id)
    ctx.conn.commit()


def retry_call(ctx, fn):
    """with_retry() that also counts retries in the run's stats."""
    return with_retry(fn, on_retry=lambda e, n: ctx.bump("retries"))
