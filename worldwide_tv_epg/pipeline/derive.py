"""Derived guides: a registry channel without a guide of its own gets one from another channel.

- **timeshift**: a channel with `timeshift = N` in the registry (`channels.json` of database, "TF1 +1") gets the guide
  of its `parent` shifted by N hours. Nothing to declare here: the registry says it.
- **inherited** (`mapping/inherit.csv`: channel, from, kind, note):
  - `same`: the channel shows the same schedule as `from` (a simulcast), it gets its guide as is;
  - `approx`: a close schedule only (a regional edition that has no guide of its own gets the national one): its
    programmes carry `approx`.

A channel's own guide (a feed mapped to it, with programmes in the coming days) always wins: deriving only fills a
gap. A derived guide can come from another derived one (a timeshift of an inherited guide); a loop derives nothing.
The derivation runs on the whole window (fresh and archived programmes), so a timeshift gets the late evening of
its parent's previous day. Its published files and `index.json` say where the guide comes from (`derived`)."""
import csv
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.pipeline.mapping import ROOT, Registry
from worldwide_tv_epg.pipeline.merge import coverage
from worldwide_tv_epg.pipeline.normalize import NO_RULES, Rules

INHERIT = ROOT / 'mapping' / 'inherit.csv'
KINDS = ('same', 'approx')
TIMESHIFT_MAX = 48


@dataclass(frozen=True)
class Rule:
    channel: str            # the channel that gets the guide
    source: str             # the channel the guide comes from
    kind: str               # timeshift | same | approx
    hours: int = 0          # timeshift only

    def info(self) -> dict:
        """What the published files say about a derived guide."""
        return {'from': self.source, **({'timeshift': self.hours} if self.kind == 'timeshift' else {'kind': self.kind})}


def read_inherit(path: Path = INHERIT) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def rules(reg: Registry, inherit: list[dict]) -> tuple[list[Rule], list[str]]:
    """The derivation rules of the registry and of `inherit.csv`, and the problems found (a rule with a problem is
    left out): an unknown or inactive channel, an unknown kind, a channel given twice, a loop."""
    out: dict[str, Rule] = {}
    problems: list[str] = []
    for cid, c in reg.channels.items():
        shift = str(c.get('timeshift') or '')
        if not shift:
            continue
        parent = c.get('parent') or ''
        if not shift.isdigit() or not 1 <= int(shift) <= TIMESHIFT_MAX:
            problems.append(f'{cid}: timeshift `{shift}` is not a number of hours from 1 to {TIMESHIFT_MAX}')
        elif parent not in reg.channels:
            problems.append(f'{cid}: timeshift of `{parent}`, not an active channel of the registry')
        else:
            out[cid] = Rule(cid, parent, 'timeshift', int(shift))
    for row in inherit:
        cid, source, kind = row.get('channel', '').strip(), row.get('from', '').strip(), row.get('kind', '').strip()
        where = f'mapping/inherit.csv {cid}'
        if kind not in KINDS:
            problems.append(f'{where}: kind `{kind}` is not one of {", ".join(KINDS)}')
        elif cid not in reg.channels or source not in reg.channels:
            problems.append(f'{where}: `{cid if cid not in reg.channels else source}` is not an active channel '
                            'of the registry')
        elif cid in out or cid == source:
            problems.append(f'{where}: already derived ({out[cid].kind} of {out[cid].source})' if cid in out
                            else f'{where}: inherits from itself')
        else:
            out[cid] = Rule(cid, source, kind)
    for cid in list(out):               # loops: a channel whose chain of sources comes back to it
        seen, cur = set(), cid
        while cur in out and cur not in seen:
            seen.add(cur)
            cur = out[cur].source
        if cur == cid:
            problems.append(f'{cid}: derivation loop ({" -> ".join(sorted(seen))})')
    looped = {p.split(':')[0] for p in problems if 'derivation loop' in p}
    return [r for cid, r in out.items() if cid not in looped], problems


def derived_programmes(rule: Rule, source: list[Programme]) -> list[Programme]:
    if rule.kind == 'timeshift':
        delta = timedelta(hours=rule.hours)
        return [replace(p, start=p.start + delta, stop=p.stop + delta if p.stop else None) for p in source]
    if rule.kind == 'approx':
        return [replace(p, approx=True) for p in source]
    return list(source)


def apply(programmes: dict[str, list[Programme]], own: set[str], all_rules: list[Rule], now: datetime,
          end: datetime, norm: Rules = NO_RULES) -> dict[str, Rule]:
    """Adds the derived guides to `programmes` (channel -> programmes of the whole window); `own`: the channels that
    have a guide of their own in the coming days (from a feed), never replaced. Returns the rules applied."""
    applied: dict[str, Rule] = {}
    pending = [r for r in all_rules if r.channel not in own]
    while pending:                      # a source that is itself derived goes first
        ready = [r for r in pending if not any(o.channel == r.source for o in pending)]
        if not ready:
            break
        for r in ready:
            pending.remove(r)
            source = programmes.get(r.source) or []
            if not source or not coverage(source, now, end, norm):
                continue
            programmes[r.channel] = derived_programmes(r, sorted(source, key=lambda p: p.start))
            applied[r.channel] = r
    return applied
