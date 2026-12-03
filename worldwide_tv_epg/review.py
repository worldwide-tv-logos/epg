"""Daily review of the mapping by Claude (.github/workflows/review.yml), without anyone after it.

Each pass (`epg run`) writes the cases to review in `review/review.json` (an artifact of the run, never published):

- **disagreements**: two feeds of one channel that disagree (pipeline/consistency.py), with the title on air in each
  every hour: one of them is mapped to the wrong channel, gives another edition, or has a time offset;
- **unmapped**: guide channels with a real guide (MIN_TITLES titles at least in the coming HOURS) mapped to nothing,
  that look like one or a few registry channels (CANDIDATES): an alias may be missing;
- **closed**: guide channels with a real guide that stand for a channel the registry says is closed (also published
  in mapping.json, where worldwide-tv-logos/database checks the channel's status).

`epg review` picks the day's cases (LIMITS, the target countries first: PRIORITY), leaving out the ones dismissed
less than KEEP_DAYS ago (`mapping/reviewed.csv`), and writes them for Claude (temp/review/summary.md). Claude settles
each one with `epg alias` (mapping/aliases.csv), `epg title` (rules/normalize.toml) or `epg dismiss` (nothing to
change, or not provable: the case comes back after KEEP_DAYS), then `epg verdict`."""
import csv
import json
import re
import unicodedata
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.pipeline import consistency
from worldwide_tv_epg.pipeline.mapping import _PREFIX, ROOT, Registry
from worldwide_tv_epg.pipeline.normalize import NO_RULES, Rules

REVIEWED = ROOT / 'mapping' / 'reviewed.csv'
HOURS = 48              # window looked at, from now
TABLE_HOURS = 24        # hours shown for a disagreement
SAMPLE = 8              # programmes shown for a guide channel
KEEP_DAYS = 90          # a dismissed case comes back after this
CANDIDATES = 0.6        # similarity of names (0-1) for a registry channel to be shown as a candidate
LIMITS = {'disagreements': 30, 'unmapped': 80}
# the countries looked at first (target countries of the applications), then every other one
PRIORITY = ('fr', 'be', 'ch', 'lu', 'mc', 'ca', 'ma', 'dz', 'tn', 'sn', 'es', 'pt', 'it', 'de', 'at', 'nl', 'uk', 'ie',
            'us', 'ar', 'br', 'cl', 'co', 'mx', 'pe', 'uy', 'ec')
def plain(name: str) -> str:
    """A name in lower-case ASCII words."""
    s = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.findall(r'[a-z0-9]+', s.replace('&', ' and ').replace('+', ' plus ')))


_COMMON = {'tv', 'the', 'channel', 'de', 'la', 'le', 'les', 'el', 'and', 'plus', 'hd', 'one', 'radio', 'live'}


def ahead(progs: list[Programme], now: datetime, rules: Rules = NO_RULES, hours: int = HOURS) -> list[Programme]:
    """The programmes of the coming hours, off-air ones left out."""
    end = now + timedelta(hours=hours)
    return [p for p in progs if now - timedelta(hours=3) <= p.start < end and not rules.is_off_air(p.title)]


def real(progs: list[Programme], now: datetime, rules: Rules = NO_RULES) -> bool:
    """A real guide: MIN_TITLES different titles at least in the coming hours (not the channel's name all day)."""
    return len({p.title for p in ahead(progs, now, rules)}) >= consistency.MIN_TITLES


def _sample(progs: list[Programme], now: datetime, rules: Rules) -> list[list[str]]:
    return [[p.start.strftime('%a %H:%M'), p.title] for p in ahead(progs, now, rules)[:SAMPLE]]


def _words(key: str) -> set[str]:
    return {w for w in key.split() if len(w) > 2 and w not in _COMMON}


class Names:
    """Registry channels found by a loose name: a word in common, then the closest names."""

    def __init__(self, reg: Registry):
        self.reg = reg
        self.keys: dict[str, list[str]] = {}
        self.by_word: dict[tuple[str, str], set[str]] = {}
        for cid, c in reg.channels.items():
            keys = [k for k in (plain(n) for n in [c.get('name', ''), *(c.get('aliases') or [])]) if k]
            self.keys[cid] = keys
            for k in keys:
                for w in _words(k):
                    self.by_word.setdefault((c.get('country', ''), w), set()).add(cid)

    def candidates(self, name: str, countries: tuple[str, ...], limit: int = 3) -> list[dict]:
        key = plain(_PREFIX.sub('', name))
        pool = set()
        for w in _words(key):
            for cc in countries:
                pool |= self.by_word.get((cc, w), set())
        scored = []
        for cid in pool:
            score = max(SequenceMatcher(None, key, k).ratio() for k in self.keys[cid])
            if score >= CANDIDATES:
                c = self.reg.channels[cid]
                scored.append({'channel': cid, 'name': c.get('name', ''), 'country': c.get('country', ''),
                               'score': round(score, 2)})
        return sorted(scored, key=lambda x: (-x['score'], x['channel']))[:limit]


def _on_air_table(chosen: list[Programme], other: list[Programme], now: datetime, rules: Rules) -> list[list[str]]:
    start = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    a = consistency.window(chosen, start, start + timedelta(hours=TABLE_HOURS), rules)
    b = consistency.window(other, start, start + timedelta(hours=TABLE_HOURS), rules)
    rows = []
    for h in range(TABLE_HOURS):
        t = start + timedelta(hours=h)
        p, q = consistency.on_air(a, t), consistency.on_air(b, t)
        rows.append([t.strftime('%a %H:%M'), p.title if p else '', q.title if q else ''])
    return rows


def collect(reg: Registry, guides: list[tuple], mapped: dict, candidates: dict, pairs: list, now: datetime,
            rules: Rules = NO_RULES) -> dict:
    """The cases of a pass (review.json). `guides`: [(feed, normalised Guide)], `mapped`: feed id -> feed_mapping(),
    `candidates`: Merged.candidates, `pairs`: consistency.check(). The `closed` entries of `mapped` without a real
    guide are removed (they are published)."""
    ids: dict[tuple[str, str], list[str]] = {}
    for fid, m in mapped.items():
        for gid, (cid, how) in m['mapped'].items():
            ids.setdefault((fid, cid), []).append(f'{gid} ({how})')
    disagreements = []
    for p in pairs:
        if not p.disagrees:
            continue
        c = reg.channels[p.channel]
        progs = candidates[p.channel]
        disagreements.append({
            'key': f'd:{p.channel}:{p.chosen}:{p.other}', **p.to_dict(), 'name': c.get('name', ''),
            'country': c.get('country', ''), 'chosen_ids': ids.get((p.chosen, p.channel), []),
            'other_ids': ids.get((p.other, p.channel), []),
            'table': _on_air_table(progs[p.chosen], progs[p.other], now, rules)})
    names = Names(reg)
    unmapped, closed = [], []
    for feed, guide in guides:
        m = mapped.get(feed.id)
        if not m:
            continue
        for gid, cid in list(m['closed'].items()):
            progs = guide.programmes.get(gid, [])
            if not real(progs, now, rules):
                del m['closed'][gid]
                continue
            c = reg.closed[cid]
            closed.append({'key': f'c:{feed.id}:{gid}', 'feed': feed.id, 'guide_id': gid,
                           'name': m['unmapped'].get(gid, ''), 'channel': cid, 'channel_name': c.get('name', ''),
                           'country': c.get('country', ''), 'programmes': _sample(progs, now, rules)})
        for gid, name in m['unmapped'].items():
            progs = guide.programmes.get(gid, [])
            if gid in m['closed'] or not real(progs, now, rules):
                continue
            found = names.candidates(name or gid.rsplit('.', 1)[0], feed.countries)
            if found:
                unmapped.append({'key': f'u:{feed.id}:{gid}', 'feed': feed.id, 'guide_id': gid, 'name': name,
                                 'countries': list(feed.countries), 'programmes': _sample(progs, now, rules),
                                 'candidates': found})
    return {'generated': now.isoformat(), 'disagreements': disagreements, 'unmapped': unmapped, 'closed': closed}


# --- decisions -----------------------------------------------------------------------------------------------------

def read_reviewed(path: Path | None = None) -> dict[str, dict]:
    path = path or REVIEWED
    if not path.is_file():
        return {}
    with path.open(encoding='utf-8', newline='') as f:
        return {r['key']: r for r in csv.DictReader(f)}


def dismiss(key: str, reason: str, today: date, path: Path | None = None) -> None:
    path = path or REVIEWED
    rows = read_reviewed(path)
    rows[key] = {'key': key, 'reason': reason.strip(), 'date': today.isoformat()}
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['key', 'reason', 'date'], lineterminator='\n')
        w.writeheader()
        w.writerows(sorted(rows.values(), key=lambda r: r['key']))


def _rank(countries) -> int:
    return min((PRIORITY.index(c) for c in countries if c in PRIORITY), default=len(PRIORITY))


def select(data: dict, reviewed: dict[str, dict], today: date) -> dict:
    """The day's cases: not dismissed in the last KEEP_DAYS, the target countries first, LIMITS of each kind."""
    def fresh(case):
        r = reviewed.get(case['key'])
        return r is None or date.fromisoformat(r['date']) < today - timedelta(days=KEEP_DAYS)
    dis = sorted(filter(fresh, data['disagreements']), key=lambda d: (_rank([d['country']]), d['share']))
    unm = sorted(filter(fresh, data['unmapped']),
                 key=lambda u: (_rank(u['countries']), -u['candidates'][0]['score'], u['feed'], u['guide_id']))
    return {'disagreements': dis[:LIMITS['disagreements']], 'unmapped': unm[:LIMITS['unmapped']],
            'left': {'disagreements': max(0, len(dis) - LIMITS['disagreements']),
                     'unmapped': max(0, len(unm) - LIMITS['unmapped'])}}


def _cell(text: str) -> str:
    return re.sub(r'\s+', ' ', text.replace('|', '/'))[:60]


def summary(day: dict) -> str:
    """The day's cases in Markdown, for Claude and for the pull request."""
    out = ['# Mapping review', '',
           f'{len(day["disagreements"])} disagreements and {len(day["unmapped"])} unmapped guide channels to review'
           f' (left for the next days: {day["left"]["disagreements"]} and {day["left"]["unmapped"]}).']
    if day['disagreements']:
        out += ['', '## Disagreements', '']
    for i, d in enumerate(day['disagreements'], 1):
        verdict = (f'agrees once the other feed is moved by {d["shift"]:+d} h' if d['shift']
                   else 'different programmes')
        out += [f'### D{i}. {d["name"]} `{d["channel"]}` ({d["country"]})', '',
                f'- key `{d["key"]}`: {d["agree"]}/{d["samples"]} times agree, {verdict}',
                f'- chosen feed `{d["chosen"]}`: ' + (', '.join(f'`{x}`' for x in d['chosen_ids']) or '?'),
                f'- other feed `{d["other"]}`: ' + (', '.join(f'`{x}`' for x in d['other_ids']) or '?'), '',
                f'| UTC | {d["chosen"]} | {d["other"]} |', '|---|---|---|']
        out += [f'| {t} | {_cell(a)} | {_cell(b)} |' for t, a, b in d['table']]
        out.append('')
    if day['unmapped']:
        out += ['', '## Unmapped guide channels', '']
    for i, u in enumerate(day['unmapped'], 1):
        out += [f'### U{i}. `{u["guide_id"]}` "{u["name"]}" in `{u["feed"]}` ({", ".join(u["countries"])})', '',
                f'- key `{u["key"]}`',
                '- candidates: ' + ', '.join(f'`{c["channel"]}` {c["name"]} ({c["country"]}, {c["score"]})'
                                             for c in u['candidates']),
                '- programmes: ' + '; '.join(f'{t} {_cell(x)}' for t, x in u['programmes']), '']
    return '\n'.join(out) + '\n'


def write(data: dict, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'review.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def read(folder: Path) -> dict:
    return json.loads((folder / 'review.json').read_text(encoding='utf-8'))
