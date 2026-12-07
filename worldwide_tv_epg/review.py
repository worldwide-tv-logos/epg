"""Daily review of the guides by Claude (.github/workflows/review.yml), with nobody after it.

Each pass (`epg run`) writes the cases to review in `review/review.json` (an artifact of the run, never published):

- **failed**: feeds that could not be read (download refused, file moved, grabber failed);
- **shifts**: feeds whose programmes are a whole number of hours apart from the other feeds on most of the channels
  they share (a wrong time offset of the whole feed: `time_offset` of the feed);
- **disagreements**: two feeds of one channel that disagree (pipeline/consistency.py), with the title on air in each
  every hour: one of them is mapped to the wrong channel, gives another edition, or has a time offset;
- **dead aliases**: aliases of mapping/aliases.csv to a channel that is no longer active in the registry;
- **unmapped**: guide channels with a real guide (MIN_TITLES titles at least in the coming HOURS) mapped to nothing,
  with the registry channels of similar names (candidates, maybe none);
- **closed**: guide channels with a real guide that stand for a channel the registry says is closed (published in
  mapping.json, where worldwide-tv-logos/database checks the channel's status);
- **editions**: editions of the registry (`parent`, not a timeshift) with no guide today while their parent has
  one, and no inherited guide yet: maybe they show its schedule (`mapping/inherit.csv`, pipeline/derive.py).

A disagreement or a feed shift is only a case once the last PASSES passes all saw it (`persistent`): a feed that
lags for a few hours, gives a filler for a while or is shifted for one run is not wrong for good, and the decisions
of the review (`none` above all) are.

`epg review` picks the day's cases (LIMITS, the target countries first: PRIORITY), leaving out the ones dismissed
less than KEEP_DAYS ago (mapping/reviewed.csv) and the channels already reported missing (mapping/missing.csv), and
writes them for Claude (temp/review/summary.md). Claude settles each one with `epg alias`, `epg unalias`,
`epg offset`, `epg title`, `epg missing` (a channel to add to the registry: published in missing.json, where
database adds it) or `epg dismiss` (nothing to change, or not provable: back after KEEP_DAYS), each with `--case`
(ledger.py); `epg gate` then decides what is merged (gate.py)."""
import csv
import json
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.pipeline import consistency
from worldwide_tv_epg.pipeline.mapping import _PREFIX, ROOT, Registry
from worldwide_tv_epg.pipeline.normalize import NO_RULES, Rules

REVIEWED = ROOT / 'mapping' / 'reviewed.csv'
MISSING = ROOT / 'mapping' / 'missing.csv'
# the page that proves an alias set by the reviewer (always one for `none`): source, guide_id, channel, proof, date
PROOFS = ROOT / 'mapping' / 'proofs.csv'
PROOF_FIELDS = ['source', 'guide_id', 'channel', 'proof', 'date']
PASSES = 3              # a disagreement or a shift is a case once this many passes in a row saw it (about 12 hours)
PERSISTENT = ('disagreements', 'shifts')
# parent and timeshift: a missing timeshift channel ("TF1 +1"), with the registry channel it repeats and its hours
MISSING_FIELDS = ['feed', 'guide_id', 'name', 'country', 'website', 'date', 'parent', 'timeshift']
HOURS = 48              # window looked at, from now
TABLE_HOURS = 24        # hours shown for a disagreement
SAMPLE = 8              # programmes shown for a guide channel
KEEP_DAYS = 90          # a dismissed case comes back after this
CANDIDATES = 0.6        # similarity of names (0-1) for a registry channel to be shown as a candidate
SHIFT_PAIRS = 3         # a feed is suspected of a wrong offset from this many channels shifted the same way...
SHIFT_SHARE = 0.5       # ... being at least this share of the channels it shares with other feeds
# cases a day: few enough for each one to get a web check (100 a day were all dismissed unchecked, December 2026)
LIMITS = {'disagreements': 30, 'unmapped': 30, 'editions': 10}
# the countries looked at first (target countries of the applications), then every other one
PRIORITY = ('fr', 'be', 'ch', 'lu', 'mc', 'ca', 'ma', 'dz', 'tn', 'sn', 'es', 'pt', 'it', 'de', 'at', 'nl', 'uk', 'ie',
            'us', 'ar', 'br', 'cl', 'co', 'mx', 'pe', 'uy', 'ec')
_COMMON = {'tv', 'the', 'channel', 'de', 'la', 'le', 'les', 'el', 'and', 'plus', 'hd', 'one', 'radio', 'live'}


def plain(name: str) -> str:
    """A name in lower-case ASCII words."""
    s = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.findall(r'[a-z0-9]+', s.replace('&', ' and ').replace('+', ' plus ')))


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


def shifted_feeds(pairs: list, names: dict[str, str]) -> list[dict]:
    """Feeds that are a whole number of hours apart from the other feeds on most of the channels they share. A pair
    shifted by h says: the other feed is h hours early, or the chosen one h hours late."""
    shared: Counter = Counter()
    shifted: dict[tuple[str, int], list[str]] = {}
    against: dict[tuple[str, int], set[str]] = {}
    for p in pairs:
        shared[p.chosen] += 1
        shared[p.other] += 1
        if p.shift:
            for fid, hours, other in ((p.other, p.shift, p.chosen), (p.chosen, -p.shift, p.other)):
                shifted.setdefault((fid, hours), []).append(p.channel)
                against.setdefault((fid, hours), set()).add(other)
    found = {k: v for k, v in shifted.items() if len(v) >= SHIFT_PAIRS and len(v) >= SHIFT_SHARE * shared[k[0]]}
    out = []
    for (fid, hours), channels in found.items():
        # each shifted pair flags both feeds: the wrong one is shifted against more feeds than the ones it is
        # shifted against (epgshare01-fr against xmltvfr and iptv-epg-fr, xmltvfr against epgshare01-fr only)
        rivals = [len(against.get((o, -hours), ())) for o in against[(fid, hours)] if (o, -hours) in found]
        if rivals and all(r > len(against[(fid, hours)]) for r in rivals):
            continue
        out.append({'key': f's:{fid}:{hours:+d}', 'feed': fid, 'hours': hours, 'shifted': len(channels),
                    'shared': shared[fid], 'against': sorted(against[(fid, hours)]),
                    'channels': sorted(names.get(c, c) for c in channels)[:20]})
    return sorted(out, key=lambda s: (-s['shifted'], s['feed']))


def collect(reg: Registry, guides: list[tuple], mapped: dict, candidates: dict, pairs: list, now: datetime,
            rules: Rules = NO_RULES, status: dict | None = None, feeds: list | None = None) -> dict:
    """The cases of a pass (review.json). `guides`: [(feed, normalised Guide)], `mapped`: feed id -> feed_mapping(),
    `candidates`: Merged.candidates, `pairs`: consistency.check(), `status`: feed id -> state of the pass, `feeds`:
    every feed. The `closed` entries of `mapped` without a real guide are removed (they are published)."""
    by_id = {f.id: f for f in feeds or []}
    failed = [{'key': f'f:{fid}', 'feed': fid, 'error': s.get('error', ''),
               'provider': by_id[fid].provider if fid in by_id else s.get('provider', ''),
               'file': by_id[fid].file if fid in by_id else 'sources/',
               'url': by_id[fid].url if fid in by_id else '',
               'grabbed': by_id[fid].grabbed if fid in by_id else False}
              for fid, s in (status or {}).items() if not s.get('ok')]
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
    dead = [{'key': f'a:{s}:{g}', 'source': s, 'guide_id': g, 'channel': cid,
             'state': f'closed ({reg.closed[cid].get("name", "")})' if cid in reg.closed else 'not in the registry'}
            for s, g, cid in reg.dead_aliases]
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
            unmapped.append({'key': f'u:{feed.id}:{gid}', 'feed': feed.id, 'guide_id': gid, 'name': name,
                             'countries': list(feed.countries), 'programmes': _sample(progs, now, rules),
                             'candidates': names.candidates(name or gid.rsplit('.', 1)[0], feed.countries)})
    channel_names = {cid: c.get('name', cid) for cid, c in reg.channels.items()}
    return {'generated': now.isoformat(), 'failed': failed, 'shifts': shifted_feeds(pairs, channel_names),
            'disagreements': disagreements, 'dead': dead, 'unmapped': unmapped, 'closed': closed}


def editions_without_guide(reg: Registry, today: dict[str, list[Programme]], inherited: set[str], now: datetime,
                           rules: Rules = NO_RULES) -> list[dict]:
    """Editions (a `parent`, no `timeshift`) without programmes today while their parent has some, and without an
    inherited guide: `today` is the published day (channel -> programmes), `inherited` the channels of inherit.csv."""
    out = []
    for cid, c in reg.channels.items():
        parent = c.get('parent') or ''
        if (not parent or c.get('timeshift') or cid in today or cid in inherited or parent not in reg.channels
                or not today.get(parent)):
            continue
        p = reg.channels[parent]
        out.append({'key': f'e:{cid}', 'channel': cid, 'name': c.get('name', cid), 'country': c.get('country', ''),
                    'website': c.get('website') or '', 'parent': parent, 'parent_name': p.get('name', parent),
                    'parent_country': p.get('country', ''), 'programmes': _sample(today[parent], now, rules)})
    return out


# --- decisions -----------------------------------------------------------------------------------------------------

def _read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def read_reviewed(path: Path | None = None) -> dict[str, dict]:
    return {r['key']: r for r in _read_csv(path or REVIEWED)}


def dismiss(key: str, reason: str, today: date, path: Path | None = None) -> None:
    path = path or REVIEWED
    rows = read_reviewed(path)
    rows[key] = {'key': key, 'reason': reason.strip(), 'date': today.isoformat()}
    _write_csv(path, ['key', 'reason', 'date'], sorted(rows.values(), key=lambda r: r['key']))


def read_missing(path: Path | None = None) -> list[dict]:
    return _read_csv(path or MISSING)


def add_missing(row: dict, path: Path | None = None) -> None:
    """A guide channel of a channel that is not in the registry yet (checked on the web): database adds it."""
    path = path or MISSING
    rows = {(r['feed'], r['guide_id']): r for r in read_missing(path)}
    rows[(row['feed'], row['guide_id'])] = {k: row.get(k, '') for k in MISSING_FIELDS}
    _write_csv(path, MISSING_FIELDS, sorted(rows.values(), key=lambda r: (r['country'], r['name'], r['feed'])))


def published_missing(mapped: dict, generated: str, path: Path | None = None) -> dict:
    """missing.json: the channels reported missing whose guide channel still maps to nothing (once database has
    added the channel, the next pass maps it by name and it leaves the list)."""
    rows = [r for r in read_missing(path) if r['guide_id'] in mapped.get(r['feed'], {}).get('unmapped', {})]
    return {'generated': generated, 'channels': rows}


def add_proof(row: dict, path: Path | None = None) -> None:
    """The page that proves an alias set by the reviewer (the last one kept per guide channel)."""
    path = path or PROOFS
    rows = {(r['source'], r['guide_id']): r for r in _read_csv(path)}
    rows[(row['source'], row['guide_id'])] = {k: row.get(k, '') for k in PROOF_FIELDS}
    _write_csv(path, PROOF_FIELDS, sorted(rows.values(), key=lambda r: (r['source'], r['guide_id'])))


def read_proofs(path: Path | None = None) -> dict[tuple[str, str], dict]:
    return {(r['source'], r['guide_id']): r for r in _read_csv(path or PROOFS)}


def persistent(data: dict, previous: list[dict]) -> dict:
    """The cases of the last pass, its disagreements and shifts kept only when the PASSES - 1 passes before it saw
    them too (`previous`: their review.json, newest first). Those left out are counted in `waiting`."""
    out = dict(data)
    waiting = {}
    for kind in PERSISTENT:
        cases = data.get(kind, [])
        if len(previous) < PASSES - 1:
            kept = []
        else:
            seen = [{c['key'] for c in p.get(kind, [])} for p in previous[:PASSES - 1]]
            kept = [c for c in cases if all(c['key'] in s for s in seen)]
        out[kind] = kept
        waiting[kind] = len(cases) - len(kept)
    out['waiting'] = waiting
    return out


def _rank(countries) -> int:
    return min((PRIORITY.index(c) for c in countries if c in PRIORITY), default=len(PRIORITY))


def select(data: dict, reviewed: dict[str, dict], today: date, missing: list[dict] = ()) -> dict:
    """The day's cases: not dismissed in the last KEEP_DAYS nor reported missing, the target countries first, the
    unmapped guide channels with candidates before the others, LIMITS of disagreements and unmapped channels."""
    reported = {f'u:{r["feed"]}:{r["guide_id"]}' for r in missing}

    def fresh(case):
        r = reviewed.get(case['key'])
        return case['key'] not in reported and (r is None or date.fromisoformat(r['date']) < today - timedelta(
            days=KEEP_DAYS))
    dis = sorted(filter(fresh, data['disagreements']), key=lambda d: (_rank([d['country']]), d['share']))
    unm = sorted(filter(fresh, data['unmapped']),
                 key=lambda u: (_rank(u['countries']), not u['candidates'],
                                -(u['candidates'][0]['score'] if u['candidates'] else 0), u['feed'], u['guide_id']))
    eds = sorted(filter(fresh, data.get('editions', [])), key=lambda e: (_rank([e['country']]), e['name']))
    eds = [e for e in eds if _rank([e['country']]) < len(PRIORITY)]      # the target countries only
    return {'failed': list(filter(fresh, data.get('failed', []))),
            'shifts': list(filter(fresh, data.get('shifts', []))), 'dead': list(filter(fresh, data.get('dead', []))),
            'disagreements': dis[:LIMITS['disagreements']], 'unmapped': unm[:LIMITS['unmapped']],
            'editions': eds[:LIMITS['editions']], 'waiting': data.get('waiting', {}),
            'left': {'disagreements': max(0, len(dis) - LIMITS['disagreements']),
                     'unmapped': max(0, len(unm) - LIMITS['unmapped']),
                     'editions': max(0, len(eds) - LIMITS['editions'])}}


def count(day: dict) -> int:
    return sum(len(day.get(k, [])) for k in ('failed', 'shifts', 'dead', 'disagreements', 'unmapped', 'editions'))


def _cell(text: str) -> str:
    return re.sub(r'\s+', ' ', text.replace('|', '/'))[:60]


def summary(day: dict) -> str:
    """The day's cases in Markdown, for Claude."""
    out = ['# Guide review', '',
           f'{len(day["failed"])} failed feeds, {len(day["shifts"])} feeds with a suspected offset, '
           f'{len(day["disagreements"])} disagreements, {len(day["dead"])} dead aliases and {len(day["unmapped"])} '
           f'unmapped guide channels, {len(day.get("editions", []))} editions without a guide to review (left for '
           f'the next days: {day["left"]["disagreements"]} disagreements, {day["left"]["unmapped"]} unmapped '
           f'guide channels and {day["left"].get("editions", 0)} editions).']
    waiting = day.get('waiting') or {}
    if any(waiting.values()):
        out += ['', f'Not shown yet, seen by fewer than the last {PASSES} passes (maybe a passing state of a feed): '
                    f'{waiting.get("disagreements", 0)} disagreements, {waiting.get("shifts", 0)} feed shifts.']
    if day['disagreements'] or day['shifts']:
        out += ['', f'Every disagreement and shift below was seen by the last {PASSES} passes (about 12 hours). '
                    'Data alone never proves which feed is wrong: check the channel\'s schedule on the web; '
                    '`epg alias ... none` needs `--proof <url>`.']
    if day['failed']:
        out += ['', '## Failed feeds', '']
    for i, f in enumerate(day['failed'], 1):
        where = 'grabbed by the iptv-org/epg grabber' if f['grabbed'] else f'downloaded from {f["url"]}'
        out += [f'### F{i}. `{f["feed"]}` ({f.get("file") or "sources/"})', '', f'- key `{f["key"]}`, {where}',
                f'- error: {f["error"]}', '']
    if day['shifts']:
        out += ['', '## Feeds with a suspected time offset', '']
    for i, s in enumerate(day['shifts'], 1):
        out += [f'### S{i}. `{s["feed"]}`: {s["hours"]:+d} h on {s["shifted"]} of the {s["shared"]} channels it shares',
                '', f'- key `{s["key"]}`: its times agree with the other feeds once {s["hours"]:+d} h is added to them',
                '- channels: ' + ', '.join(s['channels']), '']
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
    if day['dead']:
        out += ['', '## Dead aliases', '']
    for i, a in enumerate(day['dead'], 1):
        out += [f'- A{i}. key `{a["key"]}`: `{a["source"]}` `{a["guide_id"]}` -> `{a["channel"]}`, {a["state"]}']
    if day['unmapped']:
        out += ['', '## Unmapped guide channels', '']
    for i, u in enumerate(day['unmapped'], 1):
        cands = ', '.join(f'`{c["channel"]}` {c["name"]} ({c["country"]}, {c["score"]})' for c in u['candidates'])
        out += [f'### U{i}. `{u["guide_id"]}` "{u["name"]}" in `{u["feed"]}` ({", ".join(u["countries"])})', '',
                f'- key `{u["key"]}`', '- candidates: ' + (cands or 'none (`epg find` to look further)'),
                '- programmes: ' + '; '.join(f'{t} {_cell(x)}' for t, x in u['programmes']), '']
    if day.get('editions'):
        out += ['', '## Editions without a guide', '']
    for i, e in enumerate(day.get('editions', []), 1):
        out += [f'### E{i}. {e["name"]} `{e["channel"]}` ({e["country"]}), edition of {e["parent_name"]} '
                f'`{e["parent"]}` ({e["parent_country"]})', '',
                f'- key `{e["key"]}`' + (f', website {e["website"]}' if e['website'] else ''),
                '- its parent now: ' + '; '.join(f'{t} {_cell(x)}' for t, x in e['programmes']), '']
    return '\n'.join(out) + '\n'


def write(data: dict, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'review.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def read(folder: Path) -> dict:
    return json.loads((folder / 'review.json').read_text(encoding='utf-8'))
