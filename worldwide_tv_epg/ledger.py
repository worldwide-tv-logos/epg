"""Decision ledger of the daily review: every case of the day (`epg review` -> temp/review/cases.json) gets its
decisions, written by the commands of the reviewer (`--case <key>`) to temp/decisions.jsonl.

A workflow opens a gate (temp/gate/kind, written before Claude starts). With a gate open, every command that changes
the mapping needs `--case` and a `--reason`; the case must be one of the day's, the action one its kind allows, on a
guide channel it concerns. Without a gate (a maintainer on their machine) the commands work as before; `--case` still
records the decision.

Classes: A changes that add or repair (an alias to a channel, a channel reported missing, a dismissed case, a `none`
removed), B changes that take something away (an alias set to `none`, a feed offset, a live alias removed or
replaced): B needs a proof page, checked by the workflow before anything is merged (`epg proofs`)."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from worldwide_tv_epg.pipeline.mapping import ROOT

GATE = ROOT / 'temp' / 'gate'
CASES = ROOT / 'temp' / 'review' / 'cases.json'
LEDGER = ROOT / 'temp' / 'decisions.jsonl'

# what each kind of case allows (`title` is allowed on any case: a title of the feed that says it has no guide)
ACTIONS = {
    'f': {'settle', 'dismiss'},                             # failed feed: a file of sources/ fixed (settle) or not
    's': {'offset', 'unalias', 'dismiss'},                  # feed shift: offset, then the `none` set for it removed
    'd': {'alias', 'unalias', 'dismiss'},                   # disagreement
    'a': {'alias', 'unalias', 'dismiss'},                   # dead alias
    'u': {'alias', 'missing', 'dismiss'},                   # unmapped guide channel
    'e': {'settle', 'dismiss'},                             # edition without a guide: inherit.csv edited (settle)
}
SETTLE = {'f': 'fixed', 'e': 'inherited'}
_URL = re.compile(r'^https?://\S+$')


class Refused(Exception):
    """A decision the gate refuses: the message says why, for the reviewer."""


def gate_open(gate: Path | None = None) -> bool:
    return ((gate or GATE) / 'kind').is_file()


def _ids(listed: list[str]) -> list[str]:
    """Guide IDs of `chosen_ids` / `other_ids` ("F2 (alias)" -> "F2")."""
    return [re.sub(r' \([^)]*\)$', '', x) for x in listed]


def catalogue(day: dict) -> list[dict]:
    """The day's cases for the ledger: key, kind, the guide channels (feed, guide ID) the case concerns, the feeds,
    and the names a proof page should show (`terms`)."""
    out = []
    for f in day.get('failed', []):
        out.append({'key': f['key'], 'kind': 'f', 'feeds': [f['feed']], 'targets': [], 'terms': []})
    for s in day.get('shifts', []):
        out.append({'key': s['key'], 'kind': 's', 'feeds': [s['feed']], 'targets': [], 'terms': s['channels'],
                    'hours': s['hours']})
    for d in day.get('disagreements', []):
        targets = [[d['chosen'], g] for g in _ids(d['chosen_ids'])] + [[d['other'], g] for g in _ids(d['other_ids'])]
        out.append({'key': d['key'], 'kind': 'd', 'feeds': [d['chosen'], d['other']], 'targets': targets,
                    'terms': [d['name']], 'channel': d['channel']})
    for a in day.get('dead', []):
        out.append({'key': a['key'], 'kind': 'a', 'feeds': [a['source']], 'targets': [[a['source'], a['guide_id']]],
                    'terms': [], 'channel': a['channel']})
    for u in day.get('unmapped', []):
        out.append({'key': u['key'], 'kind': 'u', 'feeds': [u['feed']], 'targets': [[u['feed'], u['guide_id']]],
                    'terms': [u['name'] or u['guide_id']]})
    for e in day.get('editions', []):
        out.append({'key': e['key'], 'kind': 'e', 'feeds': [], 'targets': [], 'terms': [e['name']],
                    'channel': e['channel']})
    return out


def write_cases(cases: list[dict], path: Path | None = None) -> None:
    path = path or CASES
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding='utf-8')


def read_cases(path: Path | None = None) -> dict[str, dict]:
    path = path or CASES
    if not path.is_file():
        return {}
    return {c['key']: c for c in json.loads(path.read_text(encoding='utf-8'))}


def read(path: Path | None = None) -> list[dict]:
    path = path or LEDGER
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def pending(cases: dict[str, dict], decisions: list[dict]) -> list[str]:
    """The day's cases without any decision, in the order of the summary."""
    done = {d['case'] for d in decisions}
    return [k for k in cases if k not in done]


def check(case: str, action: str, target: tuple[str, str] | None = None, feed: str = '', *, reason: str = '',
          proof: str = '', cls: str = 'A', cases: dict[str, dict] | None = None, gate: Path | None = None) -> None:
    """Raise Refused when the gate is open and the decision is not allowed (see the module)."""
    if proof and not _URL.match(proof):
        raise Refused('--proof: the address of the page that proves it (https://...)')
    if not gate_open(gate):
        return
    if not case:
        raise Refused('--case <key>: the key of the case this decision settles (temp/review/summary.md)')
    if not reason.strip():
        raise Refused('--reason: why, in a few words (what the page shows)')
    if cls == 'B' and not proof:
        raise Refused('this change takes something away (class B): --proof <url> of the page that proves it; '
                      'feed data alone proves nothing (dismiss the case as `doubt: ...` instead)')
    known = read_cases() if cases is None else cases
    c = known.get(case)
    if c is None:
        raise Refused(f'{case}: not a case of the day (temp/review/summary.md gives the keys)')
    if action != 'title' and action not in ACTIONS[c['kind']]:
        raise Refused(f'{case}: a case of kind `{c["kind"]}` is settled with {", ".join(sorted(ACTIONS[c["kind"]]))}')
    if target is not None and action in ('alias', 'unalias', 'missing'):
        ok = list(target) in c['targets'] or (c['kind'] == 's' and target[0] in c['feeds'])
        if not ok:
            raise Refused(f'{case}: {target[0]} {target[1]} is not a guide channel of this case '
                          f'({", ".join(" ".join(t) for t in c["targets"]) or "none"})')
    if feed and c['feeds'] and feed not in c['feeds']:
        raise Refused(f'{case}: {feed} is not a feed of this case ({", ".join(c["feeds"])})')


# a dismissal that says the case was not looked at is not a decision (December 2026: 100 cases dismissed as
# "doubt: no web check done", hidden for 90 days)
_NOT_LOOKED = re.compile(r'\b(no|without|not)\b.{0,20}\b(web|check|checks|checked|search|lookup|looked)\b', re.I)


def check_dismissal(reason: str, tried: list[str], gate: Path | None = None) -> None:
    """With a gate open, a case dismissed as a doubt names the pages opened for it (`--tried`), and no dismissal
    says that the case was not checked."""
    if not gate_open(gate):
        return
    if _NOT_LOOKED.search(reason):
        raise Refused('a case is dismissed for what the pages showed, never because it was not checked: open the '
                      "channel's website or a TV listings site first")
    bad = [t for t in tried if not _URL.match(t)]
    if bad:
        raise Refused(f'--tried: addresses of the pages you opened (https://...), not {bad[0]!r}')
    if reason.strip().lower().startswith('doubt') and not tried:
        raise Refused('a doubt names the pages you opened for this case and that did not settle it: '
                      '--tried <url> (repeat it for each page)')


def record(case: str, action: str, *, target: tuple[str, str] | None = None, feed: str = '', value: str = '',
           before: str | None = None, reason: str = '', proof: str = '', cls: str = 'A',
           path: Path | None = None) -> None:
    """Append a decision. `value`: the new channel of an alias, the hours of an offset...; `before`: what it was."""
    if not case:
        return
    path = path or LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {'case': case, 'action': action, 'target': list(target) if target else None, 'feed': feed,
           'value': value, 'before': before, 'reason': reason.strip(), 'proof': proof, 'class': cls,
           'at': datetime.now(UTC).isoformat(timespec='seconds')}
    with path.open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + '\n')
