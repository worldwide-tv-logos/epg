"""Normalisation of every feed, the same whatever the source, between reading and mapping (times are already in UTC:
the readers convert them). Per channel:

1. programmes whose title says the source has no guide ("No Data", "No Event Today": rules/normalize.toml,
   `no_guide`) are removed;
2. programmes without a title, or that end before they start or when they start, are removed;
3. of two programmes starting at the same time, the longest is kept (some sources give a programme twice, first
   with no duration);
4. a programme that runs past the start of the next one ends there;
5. a description that says nothing about the programme (`no_desc`: "Aucune description", a link to the source's help
   page, or only punctuation and invisible characters) is removed, the programme kept;
6. a programme whose title is only the channel's name (one of its display names, or its guide ID), with no
   description or subtitle other than that name, is a placeholder ("ByoBlu" from 00:00 to 06:00): it is removed
   (`name_only`). A channel showing one programme all day keeps it when its programmes are described.

Programmes saying the channel is off air (`off_air`) are kept: they cover no hours when a feed is chosen
(merge.py) and are not compared between feeds (consistency.py). What was changed is counted per feed
(status.json)."""
import re
import tomllib
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from worldwide_tv_epg.model import Guide, Programme

ROOT = Path(__file__).resolve().parent.parent.parent
RULES = ROOT / 'rules' / 'normalize.toml'


def title_key(title: str) -> str:
    s = unicodedata.normalize('NFKD', title or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', s)


@dataclass(frozen=True)
class Rules:
    no_guide: frozenset[str] = field(default_factory=frozenset)     # title keys
    off_air: frozenset[str] = field(default_factory=frozenset)
    no_desc: frozenset[str] = field(default_factory=frozenset)

    def is_no_desc(self, desc: str) -> bool:
        key = title_key(desc)
        return not key or key in self.no_desc

    def is_no_guide(self, title: str) -> bool:
        return title_key(title) in self.no_guide

    def is_off_air(self, title: str) -> bool:
        return title_key(title) in self.off_air


NO_RULES = Rules()      # no title read (the default of merge and consistency, for tests)


def load(path: Path = RULES) -> Rules:
    data = tomllib.loads(path.read_text(encoding='utf-8'))
    unknown = set(data) - {'no_guide', 'off_air', 'no_desc'}
    if unknown:
        raise ValueError(f'{path.name}: unknown keys {sorted(unknown)}')
    keys = {k: frozenset(filter(None, map(title_key, data.get(k, [])))) for k in ('no_guide', 'off_air', 'no_desc')}
    if keys['no_guide'] & keys['off_air']:
        raise ValueError(f'{path.name}: titles in both lists: {sorted(keys["no_guide"] & keys["off_air"])}')
    return Rules(**keys)


def channel_keys(guide_id: str, names: list[str]) -> frozenset[str]:
    """The title keys of a channel's own names: its display names and its guide ID ("ByoBlu.it@SD" -> "byoblu")."""
    bare = guide_id.split('@')[0].rsplit('.', 1)[0]
    return frozenset(filter(None, [title_key(n) for n in names] + [title_key(bare)]))


def programmes(progs: list[Programme], rules: Rules, counts: Counter,
               own: frozenset[str] = frozenset()) -> list[Programme]:
    kept = []
    for p in progs:
        if rules.is_no_guide(p.title):
            counts['no_guide'] += 1
        elif not (p.title or '').strip():
            counts['no_title'] += 1
        elif p.stop is not None and p.stop <= p.start:
            counts['no_duration'] += 1
        else:
            if p.desc and rules.is_no_desc(p.desc):
                counts['no_desc'] += 1
                p = replace(p, desc='')
            if title_key(p.title) in own and all(not t or title_key(t) in own for t in (p.desc, p.subtitle)):
                counts['name_only'] += 1
                continue
            kept.append(p)
    by_start: dict = {}
    for p in sorted(kept, key=lambda p: p.start):
        other = by_start.get(p.start)
        if other is not None:
            counts['duplicate'] += 1
            if (other.stop or other.start) >= (p.stop or p.start):
                continue
        by_start[p.start] = p
    out = list(by_start.values())
    for i, p in enumerate(out[:-1]):
        nxt = out[i + 1].start
        if p.stop is not None and p.stop > nxt:
            counts['overlap'] += 1
            out[i] = replace(p, stop=nxt)
    return out


def descriptions(programmes: dict[str, list[Programme]], rules: Rules) -> dict[str, list[Programme]]:
    """The empty descriptions removed from programmes already normalised (archives published before a `no_desc`)."""
    return {cid: [replace(p, desc='') if p.desc and rules.is_no_desc(p.desc) else p for p in progs]
            for cid, progs in programmes.items()}


def guide(g: Guide, rules: Rules) -> tuple[Guide, Counter]:
    """The guide normalised, and what was changed. A channel left with no programme is dropped."""
    counts: Counter = Counter()
    progs = {}
    for gid, ps in g.programmes.items():
        kept = programmes(ps, rules, counts, channel_keys(gid, g.names.get(gid, [])))
        if kept:
            progs[gid] = kept
        else:
            counts['channel_emptied'] += 1
    return Guide(names=g.names, programmes=progs), counts
