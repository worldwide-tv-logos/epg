"""Health check (workflow `health`, every day): what went wrong, for Claude to fix it in the same workflow.

- the last run on main of a workflow failed (in the last eight days);
- the guides were last published more than STALE hours ago, or a feed failed (status.json);
- channels that lost their guide (index.json): programmes every day for LOST_RUN days, then none from a recent day
  on (Canal+ Sport 1 to 5, 2026-12-07: their feed kept listing them, without programmes); channels of matches only,
  with days without programmes, are not listed;
- a pull request of the bot still open after two days, or labelled review:redo for more than a day (redo.sh did not
  manage to do it again), or labelled needs:maintainer (an old label);
- an issue labelled needs:maintainer (an old label).

The list is written to temp/health.md (and the number to the workflow output `problems`); one issue labelled
`health` keeps the last list and what Claude did, and is closed when all is clear. Uses the GitHub CLI (GH_TOKEN).
"""
from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

TITLE = 'Health check'
LABEL = 'health'
IGNORED = {'pages-build-deployment'}
USER_AGENT = 'worldwide-tv-epg (+https://github.com/worldwide-tv-logos/epg)'
STATUS_URL = 'https://cdn.worldwide-tv.dev/epg/status.json'
STALE = 8               # hours: a pass is due every 6 hours
INDEX_URL = 'https://cdn.worldwide-tv.dev/epg/index.json'
LOST_RUN = 4            # days in a row with programmes before the loss
LOST_SINCE = 3          # days: a loss is listed while its last day with programmes is that recent
LOST_NAMES = 12         # channels named per country (then a count)


def gh(*args: str) -> str:
    return subprocess.run(['gh', *args], capture_output=True, text=True, check=True).stdout


def ago(iso: str, now: datetime.datetime) -> float:
    return (now - datetime.datetime.fromisoformat(iso)).total_seconds() / 86400


def read_json(url: str):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as r:
        return json.load(r)


def lost(index: dict, today: datetime.date) -> list[str]:
    """One line per country: the channels whose guide stopped (index.json `channels`: country, name, days)."""
    by_country: dict[str, list[tuple[str, str, str]]] = {}
    for cid, c in index.get('channels', {}).items():
        days = set(c.get('days') or ())
        if not days:
            continue
        last = datetime.date.fromisoformat(max(days))
        if not today - datetime.timedelta(days=LOST_SINCE) <= last < today:
            continue
        if all((last - datetime.timedelta(days=i)).isoformat() in days for i in range(LOST_RUN)):
            by_country.setdefault(c.get('country') or '?', []).append((c.get('name') or cid, cid, last.isoformat()))
    out = []
    for cc, chans in sorted(by_country.items(), key=lambda x: (-len(x[1]), x[0])):
        chans.sort()
        names = ', '.join(f'{n} (`{i}`, last {d[5:]})' for n, i, d in chans[:LOST_NAMES])
        more = f' and {len(chans) - LOST_NAMES} more' if len(chans) > LOST_NAMES else ''
        out.append(f'- **{cc}**: {len(chans)} channel(s) lost their guide (programmes every day, then none): '
                   f'{names}{more}')
    return out


def stale(now: datetime.datetime) -> list[str]:
    try:
        status = read_json(STATUS_URL)
    except Exception as exc:  # noqa: BLE001
        return [f'- guides: {STATUS_URL} could not be read ({exc})']
    generated = datetime.datetime.fromisoformat(status['generated'].replace('Z', '+00:00'))
    hours = (now - generated).total_seconds() / 3600
    out = [f'- guides last published {hours:.0f} hours ago ({status["generated"]}), more than {STALE}']\
        if hours > STALE else []
    failed = [f for f, s in status.get('sources', {}).items() if not s.get('ok')]
    if failed:
        out.append(f'- feeds that failed at the last pass: {", ".join(failed)} (the daily review handles them)')
    try:
        out += lost(read_json(INDEX_URL), now.date())
    except Exception as exc:  # noqa: BLE001
        out.append(f'- guides: {INDEX_URL} could not be read ({exc})')
    return out


def problems(now: datetime.datetime) -> list[str]:
    out = stale(now)
    runs = json.loads(gh('run', 'list', '--branch', 'main', '--limit', '300', '--json',
                         'workflowName,status,conclusion,url,createdAt,event'))
    latest: dict[str, dict] = {}
    for r in runs:                                   # newest first
        if r['status'] == 'completed' and r['workflowName'] not in latest and r['conclusion'] != 'skipped':
            latest[r['workflowName']] = r
    for name, r in sorted(latest.items()):
        if name not in IGNORED and r['conclusion'] in ('failure', 'startup_failure', 'timed_out') \
                and ago(r['createdAt'], now) <= 8:
            out.append(f'- workflow **{name}**: last run {r["conclusion"]} ({r["createdAt"][:10]}): {r["url"]}')
    for p in json.loads(gh('pr', 'list', '--state', 'open', '--limit', '100', '--json',
                           'number,title,labels,author,createdAt,url')):
        labels = {x['name'] for x in p['labels']}
        days = ago(p['createdAt'], now)
        if 'needs:maintainer' in labels:
            out.append(f'- pull request #{p["number"]} labelled needs:maintainer (old label): {p["title"]}')
        elif 'review:redo' in labels and days > 1:
            out.append(f'- pull request #{p["number"]} labelled review:redo for {days:.0f} days: {p["title"]}')
        elif p['author'].get('login', '').startswith(('github-actions', 'app/github-actions')) and days > 2:
            out.append(f'- pull request #{p["number"]} of the bot open for {days:.0f} days: {p["title"]}')
    for i in json.loads(gh('issue', 'list', '--state', 'open', '--label', 'needs:maintainer', '--limit', '100',
                           '--json', 'number,title')):
        out.append(f'- issue #{i["number"]} labelled needs:maintainer (old label): {i["title"]}')
    return out


def main() -> int:
    now = datetime.datetime.now(datetime.UTC)
    found = problems(now)
    Path('temp').mkdir(exist_ok=True)
    Path('temp/health.md').write_text('\n'.join(found) + '\n', encoding='utf-8')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'problems={len(found)}\n')
    issues = json.loads(gh('issue', 'list', '--state', 'open', '--label', LABEL, '--limit', '5', '--json', 'number'))
    number = issues[0]['number'] if issues else None
    if not found:
        if number:
            gh('issue', 'close', str(number), '--comment', f'All clear on {now:%Y-%m-%d}: closed.')
        print('all clear')
        return 0
    body = (f'Checked on {now:%Y-%m-%d %H:%M} UTC by the `health` workflow (every day; Claude fixes what is listed in '
            'the same run and comments here; closed when all is clear).\n\n' + '\n'.join(found) + '\n')
    if number:
        gh('issue', 'edit', str(number), '--body', body)
    else:
        subprocess.run(['gh', 'label', 'create', LABEL, '--color', 'd93f0b', '--description',
                        'something went wrong: fixed by Claude in the health workflow'],
                       capture_output=True, check=False)
        number = gh('issue', 'create', '--title', TITLE, '--label', LABEL, '--body', body).strip().rsplit('/', 1)[-1]
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'issue={number}\n')
    print('\n'.join(found))
    return 0


if __name__ == '__main__':
    sys.exit(main())
