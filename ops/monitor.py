"""Daily summary: what ran, what failed, what is waiting for a person. Output is Markdown,
so it can be posted to Slack/email by a scheduler or read in a terminal."""
from datetime import datetime, timedelta, timezone


def daily_summary(conn, clients, hours=24):
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    lines = [f"# Ops daily summary ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC, last {hours}h)", ""]
    for cid in clients:
        q = lambda sql, *a: conn.execute(sql, (cid, *a)).fetchall()
        runs = q("SELECT workflow, status, COUNT(*) n FROM runs WHERE client_id=? AND started_at>=? GROUP BY 1,2", since)
        stuck = q("SELECT run_id, next_index, total_items FROM runs WHERE client_id=? AND status='running'")
        dead = q("SELECT workflow, COUNT(*) n FROM dead_letters WHERE client_id=? AND status='open' GROUP BY 1")
        appr = q("SELECT workflow, COUNT(*) n FROM approvals WHERE client_id=? AND status='pending' GROUP BY 1")
        exc = q("SELECT route_to, COUNT(*) n FROM exceptions WHERE client_id=? AND status='open' GROUP BY 1 ORDER BY 2 DESC")
        blocked = q("SELECT COUNT(DISTINCT entity_id) n FROM findings WHERE client_id=? AND workflow='promos' AND severity='block'")
        fmt = lambda rows, a, b: ", ".join(f"{r[a]} {r[b]}" for r in rows) or "none"
        lines += [f"## {cid}",
                  f"- Runs: {', '.join(f'{r[0]} {r[1]} x{r[2]}' for r in runs) or 'none'}",
                  f"- Interrupted runs to resume: {', '.join(f'{r[0]} (stopped at {r[1]}/{r[2]})' for r in stuck) or 'none'}",
                  f"- Dead letters (failed after retries): {fmt(dead, 'workflow', 'n')}",
                  f"- Waiting for approval: {fmt(appr, 'workflow', 'n')}",
                  f"- Promos blocked before launch: {blocked[0]['n']}",
                  f"- Open order exceptions by team: {fmt(exc, 'route_to', 'n')}", ""]
    return "\n".join(lines)
