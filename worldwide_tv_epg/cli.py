"""Command line: `uv run epg <command>`.

  sources            list the feeds of sources/, in the order they are used
  grabs              the feeds read by an iptv-org grabber: `<feed id> <channel list>`, one per line (workflow)
  run                one pass: download, normalise, map (mapping/aliases.csv), merge, publish (see
                     docs/architecture.md)
  check              checks on a published folder: freshness, coverage, size, state of each feed, feeds that
                     disagree on a channel
"""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from worldwide_tv_epg import checks, config, sources
from worldwide_tv_epg.net import Downloader
from worldwide_tv_epg.pipeline import consistency, mapping, merge, normalize, window
from worldwide_tv_epg.publish import files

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

    archive = Path(args.archive)
    archived = {day: window.read_day(archive / day.isoformat()) for day in days if (archive / day.isoformat()).is_dir()}
    combined = window.combine(window.by_day(merged.programmes), archived, days)

    index = files.write(Path(args.out), Path(args.releases), reg, combined, merged.chosen, now)
    (Path(args.out) / 'mapping.json').write_text(json.dumps({
        'generated': index['generated'], 'dead_aliases': [list(a) for a in reg.dead_aliases], 'feeds': mapped},
        ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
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
    r.set_defaults(func=cmd_run)
    c = sub.add_parser('check', help='freshness, coverage, size and feeds of a published folder')
    c.add_argument('--out', default='public')
    c.set_defaults(func=cmd_check)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
