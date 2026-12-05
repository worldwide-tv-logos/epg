"""The clock of the workflows (workflow `clock`): starts every workflow that is due, then waits until the next one is
due and starts itself again.

GitHub delays or drops scheduled runs when it is busy (measured on these repositories: a daily workflow started from
1 to 13 h late or not at all, a weekly one a day late). A start by `workflow_dispatch` is not dropped, so the clock
starts the workflows itself: each one listed in `.github/clock.json` is due when its last start (any run but a
cancelled one, by any event) is older than its last slot. Slots:

    {"workflow": "update.yml", "daily": "03:00"}
    {"workflow": "harvest.yml", "weekly": "sun 04:00", "title": "(hunt)", "inputs": {"mode": "hunt"}}
    {"workflow": "retry.yml", "every_hours": 3, "at": "00:45"}
    {"workflow": "report.yml", "monthly": "1 07:00"}
    {"workflow": "run.yml", "every_hours": 1, "at": "00:17",
     "older_than": {"url": "https://.../status.json", "hours": 5.5}}

`title`: only the runs whose title holds it are that workflow's runs (one workflow started in several modes, its
`run-name` saying the mode). `older_than`: due when the `generated` time of that published file is that old, checked
at each slot (a pass 6 hours after the last publication, whatever started it). A workflow with a run still running
or waiting is never started again (GitHub would cancel the waiting run). The `schedule` of each workflow stays as a
fallback, and the clock itself has an hourly schedule that starts it again if its chain breaks. Uses the GitHub CLI
(GH_TOKEN) only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

UTC = dt.UTC
DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
MAX_WAIT = 60 * 60           # an hour at most: a new version of the clock takes over within the hour (a clock
                             # sleeping 6 hours kept running the old code that long after a change)
MIN_WAIT = 5 * 60


def gh(*args: str) -> str:
    return subprocess.run(['gh', *args], capture_output=True, text=True, check=True).stdout


def _hm(text: str) -> tuple[int, int]:
    h, m = text.split(':')
    return int(h), int(m)


def last_slot(spec: dict, now: dt.datetime) -> dt.datetime:
    """The latest slot of a workflow at or before `now`."""
    if 'every_hours' in spec:
        h, m = _hm(spec.get('at', '00:00'))
        anchor = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if anchor > now:
            anchor -= dt.timedelta(days=1)
        step = dt.timedelta(hours=spec['every_hours'])
        return anchor + ((now - anchor) // step) * step
    if 'daily' in spec:
        h, m = _hm(spec['daily'])
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return slot if slot <= now else slot - dt.timedelta(days=1)
    if 'weekly' in spec:
        day, at = spec['weekly'].split()
        h, m = _hm(at)
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        slot -= dt.timedelta(days=(now.weekday() - DAYS.index(day)) % 7)
        return slot if slot <= now else slot - dt.timedelta(days=7)
    if 'monthly' in spec:
        day, at = spec['monthly'].split()
        h, m = _hm(at)
        slot = now.replace(day=int(day), hour=h, minute=m, second=0, microsecond=0)
        if slot > now:
            prev = (slot.replace(day=1) - dt.timedelta(days=1)).replace(day=int(day))
            slot = prev
        return slot
    raise ValueError(f'no slot in {spec}')


def next_slot(spec: dict, now: dt.datetime) -> dt.datetime:
    """The first slot after `now`."""
    for minutes in range(1, 32 * 24 * 60, 5):
        t = now + dt.timedelta(minutes=minutes)
        if last_slot(spec, t) > now:
            return last_slot(spec, t)
    return now + dt.timedelta(days=31)


def mine(runs: list[dict], spec: dict) -> list[dict]:
    """The runs of a workflow in the mode of `spec`: with a `title`, the runs whose title holds it, or older runs whose
    title says no mode at all (before run-name was set)."""
    title = spec.get('title')
    return [r for r in runs if not title or title in r.get('displayTitle', '') or '(' not in r.get('displayTitle', '')]


def last_start(runs: list[dict], spec: dict) -> dt.datetime | None:
    """The last start of a workflow in that mode (runs newest first, from `gh run list`), cancelled runs aside."""
    for r in mine(runs, spec):
        if r.get('conclusion') != 'cancelled':
            return dt.datetime.fromisoformat(r['createdAt'])
    return None


RUNNING = ('queued', 'waiting', 'pending', 'requested', 'in_progress')


def published_age(url: str, now: dt.datetime) -> float:
    """Hours since the `generated` time of a published JSON file (a very large age when it cannot be read)."""
    import urllib.request
    try:
        request = urllib.request.Request(
            url, headers={'User-Agent': 'worldwide-tv-epg (+https://github.com/worldwide-tv-logos/epg)'})
        with urllib.request.urlopen(request, timeout=60) as r:
            generated = dt.datetime.fromisoformat(json.load(r)['generated'])
    except Exception as exc:  # noqa: BLE001 - unreadable: the workflow is started, it publishes it again
        print(f'{url} unreadable ({exc})')
        return 1e9
    return (now - generated).total_seconds() / 3600


def due(spec: dict, runs: list[dict], now: dt.datetime, age=published_age) -> bool:
    """Due: not started since its last slot (with `older_than`, rather: what it publishes is older than that many
    hours), and no run of that workflow still running or waiting (a second start would cancel the waiting one: GitHub
    keeps one waiting run per concurrency group)."""
    if any(r.get('status') in RUNNING for r in mine(runs, spec)):
        return False
    if 'older_than' in spec:
        return age(spec['older_than']['url'], now) >= spec['older_than']['hours']
    started = last_start(runs, spec)
    return started is None or started < last_slot(spec, now)


def alive(runs: list[dict], me: str, previous: str) -> list[dict]:
    """The other clocks running or about to run (the one that started this one aside: it is ending)."""
    return [r for r in runs if r['status'] in RUNNING and str(r['databaseId']) not in (me, previous)]


def main() -> int:
    specs = json.loads(Path('.github/clock.json').read_text(encoding='utf-8'))
    me, previous = os.environ.get('GITHUB_RUN_ID', ''), os.environ.get('CLOCK_PREVIOUS', '')
    clocks = json.loads(gh('run', 'list', '--workflow', 'clock.yml', '--limit', '20', '--json', 'status,databaseId'))
    if alive(clocks, me, previous):
        print('a clock is already running: nothing to do')       # one chain only
        return 0
    now = dt.datetime.now(UTC)
    for spec in specs:
        runs = json.loads(gh('run', 'list', '--workflow', spec['workflow'], '--limit', '30', '--json',
                             'createdAt,displayTitle,conclusion,status'))
        if due(spec, runs, now):
            args = [x for k, v in spec.get('inputs', {}).items() for x in ('-f', f'{k}={v}')]
            gh('workflow', 'run', spec['workflow'], *args)
            print(f'{spec["workflow"]} {spec.get("title", "")}: due since {last_slot(spec, now):%Y-%m-%d %H:%M}, '
                  'started')
        else:
            print(f'{spec["workflow"]} {spec.get("title", "")}: not due')
    after = min(next_slot(s, now) for s in specs)
    wait = max(MIN_WAIT, min(MAX_WAIT, (after - dt.datetime.now(UTC)).total_seconds() + 60))
    print(f'next slot {after:%Y-%m-%d %H:%M} UTC: waiting {wait / 60:.0f} min')
    time.sleep(wait)
    clocks = json.loads(gh('run', 'list', '--workflow', 'clock.yml', '--limit', '20', '--json', 'status,databaseId'))
    if alive(clocks, me, previous):
        print('another clock is running: the chain goes on with it')
    else:
        gh('workflow', 'run', 'clock.yml', '-f', f'previous={me}')
        print('clock started again')
    return 0


if __name__ == '__main__':
    sys.exit(main())
