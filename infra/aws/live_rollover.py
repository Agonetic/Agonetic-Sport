"""Summarize one ECS describe-tasks batch for deploy_live_stack."""

import json
import sys
from datetime import datetime


def epoch(raw):
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None


def stopped(tasks, current, floor, retry):
    # A missing task or timestamp on the second read must not clear a pending handoff.
    stopping = retry and not tasks
    latest = None
    unresolved = []
    for task in tasks:
        if (task.get("taskDefinitionArn") or "") == current:
            continue
        if str(task.get("lastStatus") or "").upper() not in ("", "STOPPED"):
            stopping = True
            continue
        at = epoch(task.get("stoppedAt"))
        if at is None:
            if not retry and task.get("taskArn"):
                unresolved.append(task["taskArn"])
            else:
                stopping = True
        elif at >= floor:
            latest = at if latest is None else max(latest, at)
    result = (int(stopping), "-" if latest is None else latest)
    return result if retry else (*result, " ".join(unresolved))


def running(tasks, current):
    starts = []
    for task in tasks:
        if (task.get("taskDefinitionArn") or "") != current:
            continue
        if str(task.get("lastStatus") or "").upper() not in ("", "RUNNING"):
            continue
        at = epoch(task.get("startedAt"))
        if at is not None:
            starts.append(at)
    return (min(starts), max(starts)) if starts else ("-", "-")


def main(mode, current, floor=None):
    raw = sys.stdin.read()
    data = json.loads(raw) if raw.strip() else {}
    if data.get("failures"):
        sys.exit(2)
    tasks = data.get("tasks") or []
    if mode == "running":
        print(*running(tasks, current))
    elif mode in ("stopped", "retry"):
        print(*stopped(tasks, current, float(floor), mode == "retry"))
    else:
        sys.exit(2)


if __name__ == "__main__":
    main(*sys.argv[1:])
