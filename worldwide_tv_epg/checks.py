"""Checks on a published folder: channels with programmes today, today's file of each country, published size,
and the state of each feed (read, mapped, chosen), and the feeds that disagree on a channel. A failed check fails
the run before deployment."""
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from worldwide_tv_epg import config
from worldwide_tv_epg.publish.files import size


def disagreements(consistency: dict | None) -> list[str]:
    """The feeds that disagree on a channel (pipeline/consistency.py): reported, never a failure (the fix is in the
    registry or in a provider file, the guides of the other channels are still published)."""
    if not consistency:
        return []
    found = sorted(consistency['disagreements'], key=lambda d: (d['shift'] == 0, d['chosen'], d['other'], d['name']))
    lines = ['', '## Feeds that disagree', '',
             f'{consistency["compared"]} pairs of feeds compared on the same channel, **{len(found)} disagreements** '
             '(a time offset in one of the two feeds, or a feed mapped to another channel or edition).']
    if found:
        lines += ['', '| Channel | Chosen feed | Other feed | Agreement | Verdict |', '|---|---|---|---|---|']
        for d in found:
            verdict = (f'times {abs(d["shift"])} h apart (other feed {"earlier" if d["shift"] > 0 else "later"})'
                       if d['shift']
                       else 'different programmes')
            lines.append(f'| {d["name"]} `{d["channel"]}` | {d["chosen"]} | {d["other"]} | '
                         f'{d["agree"]}/{d["samples"]} | {verdict} |')
    return lines


def mapping_summary(mapping: dict | None) -> list[str]:
    """Guide channels mapped to the registry, by how (pipeline/mapping.py), and aliases to no active channel."""
    if not mapping:
        return []
    how = Counter(h for f in mapping['feeds'].values() for _, h in f['mapped'].values())
    unmapped = sum(len(f['unmapped']) for f in mapping['feeds'].values())
    lines = ['', '## Mapping', '', f'Guide channels mapped: **{sum(how.values())}** ('
             + ', '.join(f'{h} {n}' for h, n in how.most_common()) + f'), not mapped: {unmapped}.']
    if mapping.get('dead_aliases'):
        lines.append(f'\nAliases of `mapping/aliases.csv` to no active channel ({len(mapping["dead_aliases"])}): '
                     + ', '.join(f'{s}:{g} -> {c}' for s, g, c in mapping['dead_aliases']))
    return lines


def check(out: Path, today: str | None = None) -> tuple[str, bool]:
    """The report (Markdown) and whether a check failed."""
    index = json.loads((out / 'index.json').read_text(encoding='utf-8'))
    status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
    today = today or datetime.now(UTC).date().isoformat()
    lines, failed = ['## Guides', '', '| Country | Channels | With today |', '|---|---|---|'], False
    for cc in index['countries']:
        chans = [c for c in index['channels'].values() if c['country'] == cc]
        if not (out / cc / f'{today}.json').is_file() and any(today in c['days'] for c in chans):
            failed = True
            lines.append(f'| {cc} | missing file {cc}/{today}.json | |')
        lines.append(f'| {cc} | {len(chans)} | {sum(today in c["days"] for c in chans)} |')
    with_today = sum(today in c['days'] for c in index['channels'].values())
    total = size(out)
    lines += ['', f'Channels with programmes today: **{with_today}**', f'Published size: **{total / 1e6:.0f} MB**', '',
              '| Feed | Provider | State |', '|---|---|---|']
    for fid, s in status['sources'].items():
        state = (f'ok, {s["channels"]} channels read, {s.get("mapped", "?")} mapped, {s.get("chosen", "?")} chosen'
                 if s['ok'] else f'FAILED: {s["error"]}')
        lines.append(f'| {fid} | {s.get("provider", "")} | {state} |')
    path = out / 'mapping.json'
    lines += mapping_summary(json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None)
    lines += disagreements(status.get('consistency'))
    if derived := status.get('derived'):
        lines += ['', '## Derived guides', '', f'Channels with a derived guide: **{derived["channels"]}**.']
        lines += [f'- {p}' for p in derived['problems']]
    if not with_today:
        failed = True
        lines.append('\n**No channel has programmes today.**')
    if total > config.SIZE_ALERT:
        failed = True
        lines.append(f'\n**Published size over {config.SIZE_ALERT / 1e6:.0f} MB '
                     '(Cloudflare R2 free plan: 10 GB, shared with database).**')
    return '\n'.join(lines) + '\n', failed
