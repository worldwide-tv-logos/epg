"""Command line: `uv run epg <command>`.

  sources            list the feeds of sources/, in the order they are used
  grabs              the feeds read by an iptv-org grabber: `<feed id> <channel list>`, one per line (workflow)
  run                one pass: download, normalise, map (mapping/aliases.csv), merge, publish (see
                     docs/architecture.md)
  check              checks on a published folder: freshness, coverage, size, state of each feed, feeds that
                     disagree on a channel

Daily review of the guides by Claude (review.py, .github/workflows/review.yml):
  review             the day's cases (review.json of the last pass) -> temp/review/summary.md
  alias              set the channel of a guide channel in mapping/aliases.csv (`none`: map it to nothing)
  unalias            remove an alias of mapping/aliases.csv
  offset             set the time offset of a feed (sources/<provider>.toml)
  missing            a guide channel of a channel not in the registry yet (mapping/missing.csv -> missing.json)
  dismiss            a case with nothing to change, or not provable: not proposed again for 90 days
  find               registry channels by name or ID
  title              add a title to rules/normalize.toml (`no_guide` or `off_air`)
  verdict            the reviewer's decision for the workflow (temp/verdict.json)
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from worldwide_tv_epg import checks, config, review, sources
from worldwide_tv_epg.net import Downloader
from worldwide_tv_epg.pipeline import consistency, mapping, merge, normalize, window
from worldwide_tv_epg.publish import files
from worldwide_tv_epg.text import match_key

ROOT = Path(__file__).resolve().parent.parent


def cmd_sources(args) -> int:
    for f in sources.load(args.sources):
        print(f'{f.id:16} {f.provider:12} rank {f.rank} {f.role:8} {",".join(f.countries):12} {f.url or f.channels}')
    return 0


def cmd_grabs(args) -> int:
    for f in sources.load(args.sources):
        if f.grabbed:
            print(f.id, f.channels)
    return 0


def cmd_run(args) -> int:
    now = datetime.now(UTC)
    days = window.days(now.date())
    feeds = sources.load(args.sources)
    rules = normalize.load(Path(args.rules))
    downloader = Downloader(Path(args.cache) if args.cache else None)
    reg = mapping.load(downloader, args.registry)
    print(f'registry: {len(reg.channels)} channels; mapping: {len(reg.aliases)} aliases'
          + (f', {len(reg.dead_aliases)} to no active channel' if reg.dead_aliases else ''))
    guides, status, mapped = [], {}, {}
    for feed in feeds:
        try:
            key = f'feeds/{feed.id}'
            raw = (downloader.local(key, Path(args.grabbed) / f'{feed.id}.xml') if feed.grabbed
                   else downloader.get(key, feed.url))
            read = sources.read(feed, raw)
        except Exception as exc:    # a feed that fails (download, unreadable file) is skipped and reported:
            status[feed.id] = {'ok': False, 'provider': feed.provider, 'error': str(exc)[:200]}   # its channels
            print(f'{feed.id}: FAILED ({exc})')                                                  # keep their archives
            continue
        guide, changed = normalize.guide(read, rules)
        guides.append((feed, guide))
        mapped[feed.id] = mapping.feed_mapping(reg, feed, read)
        status[feed.id] = {'ok': True, 'provider': feed.provider, 'channels': len(read.programmes),
                           'normalised': dict(sorted(changed.items()))}
        print(f'{feed.id}: {len(read.programmes)} channels' + (f', normalised {dict(changed)}' if changed else ''))
    merged = merge.merge(guides, reg, now, rules=rules)
    chosen = Counter(merged.chosen.values())
    for fid, n in merged.mapped.items():
        status[fid].update(mapped=n, chosen=chosen[fid])
    print(f'merged: {len(merged.programmes)} registry channels with a guide')
    pairs = consistency.check(merged.candidates, merged.chosen, now, rules=rules)
    disagreements = [{**p.to_dict(), 'name': reg.channels[p.channel].get('name', '')} for p in pairs if p.disagrees]
    print(f'consistency: {len(pairs)} pairs of feeds compared, {len(disagreements)} disagreements')
    cases = review.collect(reg, guides, mapped, merged.candidates, pairs, now, rules, status, feeds)
    review.write(cases, Path(args.review))
    print(f'review: {len(cases["failed"])} failed feeds, {len(cases["shifts"])} feeds shifted, '
          f'{len(cases["disagreements"])} disagreements, {len(cases["dead"])} dead aliases, '
          f'{len(cases["unmapped"])} unmapped guide channels, {len(cases["closed"])} of a closed channel')

    archive = Path(args.archive)
    archived = {day: window.read_day(archive / day.isoformat()) for day in days if (archive / day.isoformat()).is_dir()}
    combined = window.combine(window.by_day(merged.programmes), archived, days)

    index = files.write(Path(args.out), Path(args.releases), reg, combined, merged.chosen, now)
    (Path(args.out) / 'mapping.json').write_text(json.dumps({
        'generated': index['generated'], 'dead_aliases': [list(a) for a in reg.dead_aliases], 'feeds': mapped},
        ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    missing = review.published_missing(mapped, index['generated'])
    (Path(args.out) / 'missing.json').write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'missing: {len(missing["channels"])} channels to add to the registry')
    (Path(args.out) / 'status.json').write_text(json.dumps({
        'generated': index['generated'], 'sources': status,
        'consistency': {'compared': len(pairs), 'disagreements': disagreements}}, indent=1), encoding='utf-8')
    print(f'published: {len(index["channels"])} channels, {len(index["countries"])} countries, '
          f'{files.size(Path(args.out)) / 1e6:.0f} MB')
    return 0


def cmd_check(args) -> int:
    report, failed = checks.check(Path(args.out))
    print(report)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as fh:
            fh.write(report)
    return 1 if failed else 0


def _registry(args) -> dict:
    return json.loads(Downloader(None).get('registry/channels.json', f'{args.registry}/channels.json'))


def cmd_review(args) -> int:
    data = review.read(Path(args.data))
    day = review.select(data, review.read_reviewed(), datetime.now(UTC).date(), review.read_missing())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.md').write_text(review.summary(day), encoding='utf-8')
    n = review.count(day)
    print(f'cases: {n}')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as fh:
            fh.write(f'cases={n}\n')
    return 0


def cmd_alias(args) -> int:
    channels = {c['id']: c for c in _registry(args)['channels']}
    cid = args.channel.strip().lower()
    if cid != mapping.NONE and channels.get(cid, {}).get('status') != 'active':
        print(f'{cid}: not an active channel of the registry (`epg find` gives the IDs)', file=sys.stderr)
        return 1
    rows = {(s, g): c for s, g, c in mapping.read_aliases(mapping.ALIASES)}
    before = rows.get((args.source, args.guide_id))
    rows[(args.source, args.guide_id)] = cid
    with mapping.ALIASES.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['source', 'guide_id', 'channel'])
        w.writerows([s, g, c] for (s, g), c in sorted(rows.items()))
    name = channels.get(cid, {}).get('name', 'nothing')
    print(f'{args.source}:{args.guide_id} -> {cid} ({name})' + (f', was {before}' if before else ''))
    return 0


def cmd_unalias(args) -> int:
    rows = {(s, g): c for s, g, c in mapping.read_aliases(mapping.ALIASES)}
    if rows.pop((args.source, args.guide_id), None) is None:
        print(f'{args.source}:{args.guide_id}: no alias', file=sys.stderr)
        return 1
    with mapping.ALIASES.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['source', 'guide_id', 'channel'])
        w.writerows([s, g, c] for (s, g), c in sorted(rows.items()))
    print(f'{args.source}:{args.guide_id}: alias removed')
    return 0


def cmd_offset(args) -> int:
    """`time_offset` of one feed, in the [[feed]] block of its provider file."""
    for path in sorted(Path(args.sources).glob('*.toml')):
        text = path.read_text(encoding='utf-8')
        m = re.search(rf'^id = "{re.escape(args.feed)}"[^\n]*\n', text, re.M)
        if not m:
            continue
        end = text.find('\n[', m.end())
        end = len(text) if end < 0 else end
        block = text[m.end():end]
        value = f'{args.hours:g}'
        line = f'time_offset = {value}' + (f'          # {args.reason.strip()}' if args.reason else '') + '\n'
        old = re.search(r'^time_offset = [^\n]*\n', block, re.M)
        block = block[:old.start()] + line + block[old.end():] if old else line + block
        if args.hours == 0:
            block = block.replace(line, '')
        path.write_text(text[:m.end()] + block + text[end:], encoding='utf-8')
        sources.load(Path(args.sources))                # still valid
        print(f'{args.feed}: time_offset {value} h ({path.name})')
        return 0
    print(f'{args.feed}: no such feed in {args.sources}', file=sys.stderr)
    return 1


def cmd_missing(args) -> int:
    if not re.match(r'^[a-z]{2}$', args.country):
        print('--country: a two-letter code', file=sys.stderr)
        return 1
    review.add_missing({'feed': args.feed, 'guide_id': args.guide_id, 'name': args.name.strip(),
                        'country': args.country, 'website': args.website or '',
                        'date': datetime.now(UTC).date().isoformat()})
    print(f'{args.feed}:{args.guide_id}: {args.name} ({args.country}) to add to the registry')
    return 0


def cmd_dismiss(args) -> int:
    review.dismiss(args.key, args.reason, datetime.now(UTC).date())
    print(f'{args.key}: dismissed for {review.KEEP_DAYS} days')
    return 0


def cmd_find(args) -> int:
    key = match_key(args.text)
    found = 0
    for c in _registry(args)['channels']:
        if args.country and c.get('country') != args.country.lower():
            continue
        names = [c.get('name', ''), *(c.get('aliases') or []), *(c.get('iptv_ids') or [])]
        if c['id'] == args.text.lower() or any(key and key in match_key(n) for n in names):
            found += 1
            print(f'{c["id"]}  {c.get("name", "")}  ({c.get("country", "")}, {c.get("status", "")})'
                  + (f'  iptv-org {",".join(c["iptv_ids"])}' if c.get('iptv_ids') else '')
                  + (f'  edition of {c["parent"]}' if c.get('parent') else '')
                  + (f'  other names: {"; ".join(c["aliases"])}' if c.get('aliases') else ''))
            if found >= args.limit:
                break
    if not found:
        print('nothing found')
    return 0


def cmd_title(args) -> int:
    path = Path(args.rules)
    text = path.read_text(encoding='utf-8')
    if normalize.title_key(args.title) in getattr(normalize.load(path), args.kind):
        print(f'already in {args.kind}')
        return 0
    start = re.search(rf'^{args.kind} = \[\n', text, re.M).end()
    end = text.index('\n]', start - 1)
    line = '    ' + json.dumps(args.title, ensure_ascii=False) + ','
    if args.reason:
        line += f'  # {args.reason.strip()}'
    path.write_text(text[:end] + '\n' + line + text[end:], encoding='utf-8')
    normalize.load(path)                # still valid
    print(f'{args.kind}: added {args.title!r}')
    return 0


def cmd_verdict(args) -> int:
    out = Path('temp') / 'verdict.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({'state': args.state, 'text': args.text.strip()}, ensure_ascii=False), encoding='utf-8')
    print(f'verdict: {args.state}')
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog='epg', description='TV guides keyed by worldwide-tv-logos channel IDs')
    p.add_argument('--sources', default=str(ROOT / 'sources'), help='folder of the provider files')
    p.add_argument('--rules', default=str(normalize.RULES), help='titles read by the normalisation')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('sources', help='list the feeds').set_defaults(func=cmd_sources)
    sub.add_parser('grabs', help='the feeds read by an iptv-org grabber').set_defaults(func=cmd_grabs)
    r = sub.add_parser('run', help='one pass: download, map, merge, publish')
    r.add_argument('--registry', default=config.REGISTRY_URL)
    r.add_argument('--archive', default='archive', help='past days: the daily releases, downloaded by the workflow')
    r.add_argument('--releases', default='releases', help='files of the daily releases, uploaded by the workflow')
    r.add_argument('--out', default='public', help='folder published on GitHub Pages')
    r.add_argument('--grabbed', default='grabbed', help='guides written by the iptv-org grabbers, `<feed id>.xml`')
    r.add_argument('--cache',help='folder of downloaded files: reused when present (replay), saved otherwise')
    r.add_argument('--review', default='review', help='cases for the daily review (review.json), never published')
    r.set_defaults(func=cmd_run)
    c = sub.add_parser('check', help='freshness, coverage, size and feeds of a published folder')
    c.add_argument('--out', default='public')
    c.set_defaults(func=cmd_check)
    v = sub.add_parser('review', help="the day's cases to review -> temp/review/summary.md")
    v.add_argument('--data', default='review', help='folder of review.json (artifact of the last pass)')
    v.add_argument('--out', default='temp/review')
    v.set_defaults(func=cmd_review)
    a = sub.add_parser('alias', help='set the channel of a guide channel (mapping/aliases.csv)')
    a.add_argument('source', help='feed ID, e.g. iptv-epg-fr')
    a.add_argument('guide_id')
    a.add_argument('channel', help='registry channel ID (ch_...), or none: the guide channel maps to nothing')
    a.add_argument('--registry', default=config.REGISTRY_URL)
    a.set_defaults(func=cmd_alias)
    u = sub.add_parser('unalias', help='remove an alias of mapping/aliases.csv')
    u.add_argument('source')
    u.add_argument('guide_id')
    u.set_defaults(func=cmd_unalias)
    o = sub.add_parser('offset', help='set the time offset of a feed, in hours (0 removes it)')
    o.add_argument('feed')
    o.add_argument('hours', type=float)
    o.add_argument('--reason', default='')
    o.set_defaults(func=cmd_offset)
    m = sub.add_parser('missing', help='a guide channel of a channel not in the registry yet: database adds it')
    m.add_argument('feed')
    m.add_argument('guide_id')
    m.add_argument('--name', required=True, help='the channel name, as the channel itself writes it')
    m.add_argument('--country', required=True, help='two-letter code of the country it is made for')
    m.add_argument('--website', default='', help='the channel website, when it has one')
    m.set_defaults(func=cmd_missing)
    d = sub.add_parser('dismiss', help=f'nothing to change for a case: not proposed again for {review.KEEP_DAYS} days')
    d.add_argument('key')
    d.add_argument('--reason', required=True)
    d.set_defaults(func=cmd_dismiss)
    f = sub.add_parser('find', help='registry channels by name, other name, iptv-org ID or our ID')
    f.add_argument('text')
    f.add_argument('--country')
    f.add_argument('--limit', type=int, default=20)
    f.add_argument('--registry', default=config.REGISTRY_URL)
    f.set_defaults(func=cmd_find)
    t = sub.add_parser('title', help='add a title read by the normalisation (rules/normalize.toml)')
    t.add_argument('kind', choices=['no_guide', 'off_air'])
    t.add_argument('title')
    t.add_argument('--reason', default='')
    t.set_defaults(func=cmd_title)
    w = sub.add_parser('verdict', help='the reviewer decision: ready (merged) or hold (left open)')
    w.add_argument('state', choices=['ready', 'hold'])
    w.add_argument('text')
    w.set_defaults(func=cmd_verdict)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
