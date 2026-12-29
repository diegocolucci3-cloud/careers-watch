#!/usr/bin/env python3
"""Everything the scheduled Claude task has not processed yet, merged over all runs since a given time.

  python pending.py ticketing 2026-12-28T11:00:32+00:00
  python pending.py tech      2026-12-28T11:10:34+00:00

data/new.json only holds the latest run, so a run that starts late, or two runs between two checks,
used to be missed or overwritten. Every run is a commit, so this reads them all from the git history
(needs a full clone, not --depth 1) and prints one merged JSON:
  runs            run_at of every run after the given time (empty = the script has not run since)
  processed_to    run_at to record as the new "processed up to" value
  latest_run_at   run_at of the newest run in the repo
  new, baseline_items, closed   as in new.json, merged: a posting that opened and closed in between is
                  only listed in opened_and_closed; one that closed and came back is not in closed
  errors          the latest run's errors; errors_by_run has them all
  warnings, details_coverage
"""
import datetime
import json
import subprocess
import sys

FILES = {"ticketing": "data/new.json", "tech": "data/tech/new.json"}


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


def ts(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def alert(it):
    return str(it.get("id", "")).startswith(("page-", "list-"))


def history(path):
    """Every version of the file, oldest first, one per run."""
    runs = {}
    for h in git("log", "--format=%H", "--", path).split():
        try:
            d = json.loads(git("show", f"{h}:{path}"))
        except (ValueError, subprocess.CalledProcessError):
            continue
        if d.get("run_at"):
            runs.setdefault(ts(d["run_at"]), d)
    return [runs[k] for k in sorted(runs)]


def merge(runs):
    new, base, closed, alerts, gone = {}, {}, {}, {}, []
    for d in runs:
        for it in d.get("closed", []):
            if alert(it):
                continue
            k = (it["company"], it["id"])
            was_new = new.pop(k, None) or base.pop(k, None)
            if was_new and not was_new.get("reopened"):
                gone.append({f: it.get(f) for f in ("company", "title", "url")})
            else:
                closed[k] = it
        for group, target in (("new", new), ("baseline_items", base)):
            for it in d.get(group) or []:
                k = (it["company"], it["id"])
                if alert(it):              # page-change alert: keep the newest text, collect all changed lines
                    old = alerts.get(it["company"], {})
                    it = dict(it)
                    for f in ("added", "removed"):
                        lines = old.get(f, []) + [l for l in it.get(f, []) if l not in old.get(f, [])]
                        if lines:
                            it[f] = lines
                    alerts[it["company"]] = it
                    continue
                back = [g for g in gone if g["url"] == it.get("url")]
                gone = [g for g in gone if g not in back]
                if closed.pop(k, None) or back:
                    it = dict(it, reopened=True)
                target[k] = it
    return (list(new.values()) + list(alerts.values()), list(base.values()), list(closed.values()), gone)


def main(watch, since):
    runs = history(FILES[watch])
    todo = [d for d in runs if ts(d["run_at"]) > ts(since)]
    new, base, closed, gone = merge(todo)
    last = todo[-1] if todo else {}
    details = [it["details"] for it in new + base if it.get("details")]
    with_text = sum(bool(d.get("text")) for d in details)
    return {
        "watch": watch,
        "runs": [d["run_at"] for d in todo],
        "processed_to": last.get("run_at", since),
        "latest_run_at": runs[-1]["run_at"] if runs else None,
        "new": new, "baseline_items": base, "closed": closed, "opened_and_closed": gone,
        "errors": last.get("errors", {}),
        "errors_by_run": {d["run_at"]: sorted(d["errors"]) for d in todo if d.get("errors")},
        "warnings": last.get("warnings", {}),
        "baseline_sources": sorted({s for d in todo for s in d.get("baseline_sources") or []}),
        "details_coverage": {"with_text": with_text, "without_text": len(details) - with_text},
    }


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], sys.argv[2]), indent=1, ensure_ascii=False))
