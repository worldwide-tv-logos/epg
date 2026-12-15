"""Command line: `uv run epg <command>`.

  sources            list the feeds of sources/, in the order they are used (`--country es`: the feeds of a country)
  grabs              the feeds read by an iptv-org grabber: `<feed id> <channel list>`, one per line
  grab               grab feeds of kind iptv-org (`--all` in the workflow), with the grabbers at the commit of
                     sources/providers.toml (cloned in grabber/ the first time)
  run                one pass: download, normalise, map (mapping/aliases.csv), merge, publish (see
                     docs/architecture.md)
  check              checks on a published folder: freshness, coverage, size, state of each feed, feeds that
                     disagree on a channel

Daily review of the guides by Claude (review.py, .github/workflows/review.yml):
  review             the day's cases (review.json of the last pass) -> temp/review/summary.md
  alias              set the channel of a guide channel in mapping/aliases.csv (`none`: map it to nothing)
  unalias            remove an alias of mapping/aliases.csv
  offset             set the time offset of a feed (sources/<country>/<provider>.toml)
  missing            a guide channel of a channel not in the registry yet (mapping/missing.csv -> missing.json)
  dismiss            a case with nothing to change, or not provable: not proposed again for 90 days
  find               registry channels by name or ID
  title              add a title to rules/normalize.toml (`no_guide`, `off_air`, or a description: `no_desc`)
  settle             a case settled by editing a file (a feed fixed in sources/, mapping/inherit.csv)
  pending            the day's cases without a decision yet (ledger.py: temp/decisions.jsonl)
  gate               what of the review is merged (gate.py): proofs checked, changes without a decision put back
  verdict            the reviewer's decision for the workflow (temp/verdict.json)

With a gate open (temp/gate/kind, written by the workflow), every decision needs `--case <key>` and `--reason`, and
the ones that take something away a `--proof <url>` (ledger.py).
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from worldwide_tv_epg import checks, config, ledger, review, sources
from worldwide_tv_epg.net import Downloader
from worldwide_tv_epg.pipeline import consistency, derive, mapping, merge, normalize, window
from worldwide_tv_epg.publish import files
from worldwide_tv_epg.text import match_key

ROOT = Path(__file__).resolve().parent.parent


def cmd_sources(args) -> int:
    for f in sources.load(args.sources):
        if args.country and args.country not in f.countries:
            continue
        print(f'{f.id:20} {f.provider:12} rank {f.rank} {f.role:8} {",".join(f.countries):12} '
              f'{f.url or "grabbed: " + f.channels}')
    return 0


def cmd_grabs(args) -> int:
    for f in sources.load(args.sources):
        if f.grabbed:
            print(f.id, f.channels)
    return 0


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8',
                          errors='replace')


def _grabber(folder: Path, sources_folder: Path) -> None:
    """The iptv-org/epg grabbers at the commit of providers.toml in `folder`, with their packages (once)."""
    g = sources.grabber(sources_folder)
    mark = folder / '.epg-commit'
    if mark.is_file() and mark.read_text(encoding='utf-8').strip() == g.commit:
        return
    folder.mkdir(parents=True, exist_ok=True)
    git = shutil.which('git') or 'git'
    if not (folder / '.git').is_dir():
        _run([git, 'init', '-q'], folder)
        _run([git, 'remote', 'add', 'origin', f'https://github.com/{g.repository}.git'], folder)
    print(f'grabber: {g.repository} at {g.commit[:12]}')
    _run([git, 'fetch', '-q', '--depth', '1', 'origin', g.commit], folder)
    _run([git, 'checkout', '-q', '--force', 'FETCH_HEAD'], folder)
    _run([shutil.which('npm') or 'npm', 'ci', '--no-audit', '--no-fund'], folder)
    mark.write_text(g.commit + '\n', encoding='utf-8')


def cmd_grab(args) -> int:
    """Grab the websites of feeds of kind iptv-org into `--out/<feed id>.xml` (the workflow runs it with --all)."""
    feeds = [f for f in sources.load(args.sources) if f.grabbed]
    chosen = feeds if args.all else [f for f in feeds if f.id in args.feeds]
    unknown = set(args.feeds) - {f.id for f in feeds}
    if unknown or not chosen:
        print(f'no grabbed feed {sorted(unknown)}; grabbed feeds: {", ".join(f.id for f in feeds)}', file=sys.stderr)
        return 1
    folder, out = Path(args.grabber).resolve(), Path(args.out).resolve()
    _grabber(folder, Path(args.sources))
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for f in chosen:
        channels = Path(args.sources).resolve().parent / f.channels
        grab = dict(f.grab)            # days, max_connections, timeout, delay: sources/providers.toml
        cmd = [shutil.which('npm') or 'npm', 'run', 'grab', '---', f'--channels={channels}',
               f'--output={out / (f.id + ".xml")}', f'--days={args.days or grab["days"]}',
               f'--maxConnections={grab["max_connections"]}', f'--timeout={grab["timeout"] * 1000}']
        if 'delay' in grab:
            cmd.append(f'--delay={grab["delay"] * 1000}')
        try:
            done = _run(cmd, folder)
            tail = re.sub(r'\x1b\[[0-9;]*m|[^\x20-\x7e]', '', ' '.join(done.stdout.strip().splitlines()[-2:]))
            print(f'{f.id}: {" ".join(tail.split())}')       # the grabber's summary, without colours and symbols
            for line in grab_problems(done.stdout, done.stderr):
                print(f'{f.id}: {line}')
        except subprocess.CalledProcessError as exc:      # a site that fails: the pass reports the feed as failed
            failed += 1
            print(f'{f.id}: grabber failed ({(exc.stderr or exc.stdout or "").strip()[-300:]})')
    return 1 if failed else 0


def grab_problems(stdout: str, stderr: str, most: int = 5) -> list[str]:
    """Why a grab gave little, for the log of the pass: the requests that gave no programme, and the distinct errors
    of the grabber (its `ERR:` lines, and what a site's config writes to stderr, such as a refused token), at most
    `most` of them, each cut to 200 characters."""
    clean = [' '.join(re.sub(r'\x1b\[[0-9;]*m|[^\x20-\x7e]', ' ', line).split())
             for line in (stdout + '\n' + stderr).splitlines()]
    requests = [line for line in clean if re.search(r'\(\d+ programs?\)$', line)]
    empty = [line for line in requests if line.endswith('(0 programs)')]
    errors = list(dict.fromkeys(line[line.index('ERR:'):] if 'ERR:' in line else line for line in clean
                                if 'ERR:' in line or re.search(r'Error|status code|ECONN|ETIMEDOUT|timeout of', line)))
    found = [f'{len(empty)} of {len(requests)} requests gave no programme'] if empty else []
    return found + [e[:200] for e in errors[:most]]


def shortfall(feed, read: int, root: Path) -> str:
    """Why a feed that was read gave too little: no channel, fewer than its `min_channels`, or else a grabbed feed (a
    website that broke, or now refuses the workflow) under half of its channel list. '' when it gave enough."""
    if not read:
        return 'no channel read'
    if feed.min_channels:
        return f'{read} channels read, fewer than its min_channels ({feed.min_channels})' \
            if read < feed.min_channels else ''
    if feed.grabbed:
        listed = len(re.findall(r'<channel\b', (root / feed.channels).read_text(encoding='utf-8')))
        if read * 2 < listed:
            return f'{read} of the {listed} channels of its list grabbed'
    return ''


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
        short = shortfall(feed, len(read.programmes), Path(args.sources).resolve().parent)
        if short:                   # its programmes are still used; the feed is reported (health, daily review)
            status[feed.id].update(ok=False, error=short)
        print(f'{feed.id}: {len(read.programmes)} channels' + (f', normalised {dict(changed)}' if changed else '')
              + (f', FAILED ({short})' if short else ''))
    merged = merge.merge(guides, reg, now, rules=rules)
    chosen = Counter(merged.chosen.values())
    for fid, n in merged.mapped.items():
        status[fid].update(mapped=n, chosen=chosen[fid])
    print(f'merged: {len(merged.programmes)} registry channels with a guide')
    # a channel with its own guide and a derivation rule: the derived guide is compared too (a wrong timeshift shows)
    end = now + timedelta(days=config.FUTURE_DAYS)
    own = {cid for cid, progs in merged.programmes.items() if merge.coverage(progs, now, end, rules)}
    derive_rules, derive_problems = derive.rules(reg, derive.read_inherit(Path(args.inherit)))
    for r in derive_rules:
        if r.kind != 'approx' and r.channel in own and merged.programmes.get(r.source):
            merged.candidates.setdefault(r.channel, {})['derived'] = derive.derived_programmes(
                r, merged.programmes[r.source])
    pairs = consistency.check(merged.candidates, merged.chosen, now, rules=rules)
    disagreements = [{**p.to_dict(), 'name': reg.channels[p.channel].get('name', '')} for p in pairs if p.disagrees]
    print(f'consistency: {len(pairs)} pairs of feeds compared, {len(disagreements)} disagreements')
    cases = review.collect(reg, guides, mapped, merged.candidates, pairs, now, rules, status, feeds)
    review.write(cases, Path(args.review))
    print(f'review: {len(cases["failed"])} failed feeds, {len(cases["shifts"])} feeds shifted, '
          f'{len(cases["disagreements"])} disagreements, {len(cases["dead"])} dead aliases, '
          f'{len(cases["unmapped"])} unmapped guide channels, {len(cases["closed"])} of a closed channel')

    archive = Path(args.archive)
    archived = {day: normalize.descriptions(window.read_day(archive / day.isoformat()), rules)
                for day in days if (archive / day.isoformat()).is_dir()}
    combined = window.combine(window.by_day(merged.programmes), archived, days)

    # derived guides (timeshifts, inherited guides) fill the channels without a guide of their own
    whole, chosen = window.flatten(combined), dict(merged.chosen)
    applied = derive.apply(whole, own, derive_rules, now, end, rules)
    window.replace_channels(combined, {cid: whole[cid] for cid in applied})
    chosen.update({cid: 'derived' for cid in applied})
    derived = {cid: r.info() for cid, r in applied.items()}
    print(f'derived: {len(applied)} channels ({sum(r.kind == "timeshift" for r in applied.values())} timeshifts)'
          + (f', {len(derive_problems)} problems' if derive_problems else ''))
    for p in derive_problems:
        print(f'  {p}')

    inherited = {r['channel'] for r in derive.read_inherit(Path(args.inherit))}
    cases['editions'] = review.editions_without_guide(reg, combined.get(now.date(), {}), inherited, now, rules)
    review.write(cases, Path(args.review))
    print(f'review: {len(cases["editions"])} editions without a guide')

    index = files.write(Path(args.out), Path(args.releases), reg, combined, chosen, now, derived)
    (Path(args.out) / 'mapping.json').write_text(json.dumps({
        'generated': index['generated'], 'dead_aliases': [list(a) for a in reg.dead_aliases], 'feeds': mapped},
        ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    missing = review.published_missing(mapped, index['generated'])
    (Path(args.out) / 'missing.json').write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'missing: {len(missing["channels"])} channels to add to the registry')
    (Path(args.out) / 'status.json').write_text(json.dumps({
        'generated': index['generated'], 'sources': status,
        'consistency': {'compared': len(pairs), 'disagreements': disagreements},
        'derived': {'channels': len(applied), 'problems': derive_problems}}, indent=1), encoding='utf-8')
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
    previous = [review.read(Path(p)) for p in args.previous if (Path(p) / 'review.json').is_file()]
    data = review.persistent(data, previous)
    day = review.select(data, review.read_reviewed(), datetime.now(UTC).date(), review.read_missing())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.md').write_text(review.summary(day), encoding='utf-8')
    ledger.write_cases(ledger.catalogue(day), out / 'cases.json')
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
    proof = (args.proof or '').strip()
    if proof and not re.match(r'^https?://\S+', proof):
        print('--proof: the address of the page that proves it (https://...)', file=sys.stderr)
        return 1
    if cid == mapping.NONE and not proof:
        print('none: --proof <url> is required, the page (the channel\'s schedule, a TV listings site) showing that '
              'this guide is wrong; feed data alone proves nothing (dismiss the case as a doubt instead)',
              file=sys.stderr)
        return 1
    rows = {(s, g): c for s, g, c in mapping.read_aliases(mapping.ALIASES)}
    before = rows.get((args.source, args.guide_id))
    # class B: set to none, or a live alias replaced by another channel
    cls = 'B' if before != cid and (cid == mapping.NONE or before not in (None, mapping.NONE)) else 'A'
    target = (args.source, args.guide_id)
    try:
        ledger.check(args.case, 'alias', target, reason=args.reason, proof=proof, cls=cls)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    rows[(args.source, args.guide_id)] = cid
    with mapping.ALIASES.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['source', 'guide_id', 'channel'])
        w.writerows([s, g, c] for (s, g), c in sorted(rows.items()))
    if proof:
        review.add_proof({'source': args.source, 'guide_id': args.guide_id, 'channel': cid, 'proof': proof,
                          'date': datetime.now(UTC).date().isoformat()})
    ledger.record(args.case, 'alias', target=target, value=cid, before=before, reason=args.reason, proof=proof,
                  cls=cls)
    name = channels.get(cid, {}).get('name', 'nothing')
    print(f'{args.source}:{args.guide_id} -> {cid} ({name})' + (f', was {before}' if before else ''))
    return 0


def cmd_unalias(args) -> int:
    rows = {(s, g): c for s, g, c in mapping.read_aliases(mapping.ALIASES)}
    target = (args.source, args.guide_id)
    before = rows.pop(target, None)
    if before is None:
        print(f'{args.source}:{args.guide_id}: no alias', file=sys.stderr)
        return 1
    # removing a `none` or an alias to a channel gone repairs; removing a live alias takes it away
    dead = (ledger.read_cases().get(args.case) or {}).get('kind') == 'a'
    cls = 'A' if before == mapping.NONE or dead else 'B'
    try:
        ledger.check(args.case, 'unalias', target, reason=args.reason, proof=args.proof, cls=cls)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    with mapping.ALIASES.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['source', 'guide_id', 'channel'])
        w.writerows([s, g, c] for (s, g), c in sorted(rows.items()))
    ledger.record(args.case, 'unalias', target=target, before=before, reason=args.reason, proof=args.proof, cls=cls)
    print(f'{args.source}:{args.guide_id}: alias removed')
    return 0


def cmd_offset(args) -> int:
    """`time_offset` of one feed, in its [[feed]] block (sources/<country>/<provider>.toml)."""
    try:
        ledger.check(args.case, 'offset', feed=args.feed, reason=args.reason, proof=args.proof, cls='B')
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    for path in sorted(Path(args.sources).glob('*/*.toml')):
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
        ledger.record(args.case, 'offset', feed=args.feed, value=value, reason=args.reason, proof=args.proof,
                      cls='B')
        print(f'{args.feed}: time_offset {value} h ({path.parent.name}/{path.name})')
        return 0
    print(f'{args.feed}: no such feed in {args.sources}', file=sys.stderr)
    return 1


def cmd_missing(args) -> int:
    if not re.match(r'^[a-z]{2}$', args.country):
        print('--country: a two-letter code', file=sys.stderr)
        return 1
    if args.timeshift and not (1 <= args.timeshift <= derive.TIMESHIFT_MAX and args.parent):
        print(f'--timeshift: hours from 1 to {derive.TIMESHIFT_MAX}, with --parent (the channel it repeats)',
              file=sys.stderr)
        return 1
    target = (args.feed, args.guide_id)
    try:
        ledger.check(args.case, 'missing', target, reason=args.reason or args.name, proof=args.website)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.parent:
        parent = next((c for c in _registry(args)['channels'] if c['id'] == args.parent), None)
        if parent is None or parent.get('status') != 'active':
            print(f'--parent: {args.parent} is not an active channel of the registry (`epg find`)', file=sys.stderr)
            return 1
    review.add_missing({'feed': args.feed, 'guide_id': args.guide_id, 'name': args.name.strip(),
                        'country': args.country, 'website': args.website or '',
                        'date': datetime.now(UTC).date().isoformat(), 'parent': args.parent or '',
                        'timeshift': str(args.timeshift or '')})
    ledger.record(args.case, 'missing', target=target, value=args.name.strip(), reason=args.reason or args.name,
                  proof=args.website or '')
    print(f'{args.feed}:{args.guide_id}: {args.name} ({args.country})'
          + (f', timeshift +{args.timeshift} h of {args.parent}' if args.timeshift else
             f', edition of {args.parent}' if args.parent else '') + ' to add to the registry')
    return 0


def cmd_dismiss(args) -> int:
    tried = [t.strip() for t in args.tried if t.strip()]
    try:
        ledger.check(args.key, 'dismiss', reason=args.reason)
        ledger.check_dismissal(args.reason, tried)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    review.dismiss(args.key, args.reason, datetime.now(UTC).date())
    if ledger.gate_open() or args.key in ledger.read_cases():
        ledger.record(args.key, 'dismiss', reason=args.reason, proof=' '.join(tried))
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
                  + (f'  timeshift +{c["timeshift"]} h of {c["parent"]}' if c.get('timeshift') and c.get('parent')
                     else f'  edition of {c["parent"]}' if c.get('parent') else '')
                  + (f'  other names: {"; ".join(c["aliases"])}' if c.get('aliases') else ''))
            if found >= args.limit:
                break
    if not found:
        print('nothing found')
    return 0


def cmd_title(args) -> int:
    try:
        ledger.check(args.case, 'title', reason=args.reason)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    ledger.record(args.case, 'title', value=f'{args.kind}: {args.title}', reason=args.reason)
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


def cmd_settle(args) -> int:
    """A case settled by editing a file: a feed of sources/ fixed (`fixed`), mapping/inherit.csv (`inherited`)."""
    case = ledger.read_cases().get(args.case)
    if case is not None and ledger.SETTLE.get(case['kind']) != args.how:
        how = ledger.SETTLE.get(case['kind'], '(not settled this way)')
        print(f'{args.case}: settle a case of kind `{case["kind"]}` as {how}', file=sys.stderr)
        return 1
    try:
        ledger.check(args.case, 'settle', reason=args.reason, proof=args.proof)
    except ledger.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    ledger.record(args.case, 'settle', value=args.how, reason=args.reason, proof=args.proof,
                  feed=(case or {}).get('feeds', [''])[0] if case and case['feeds'] else '')
    print(f'{args.case}: {args.how}')
    return 0


def cmd_pending(args) -> int:
    cases = ledger.read_cases(Path(args.cases))
    left = ledger.pending(cases, ledger.read(Path(args.ledger)))
    for key in left:
        print(key)
    print(f'{len(left)} of {len(cases)} cases without a decision', file=sys.stderr)
    return 1 if left else 0


def cmd_gate(args) -> int:
    from worldwide_tv_epg import gate, proofs
    hosts = {f.id: proofs.host(f.url) for f in sources.load(Path(args.sources)) if f.url}
    out = gate.run(ROOT, ledger.read_cases(Path(args.cases)), ledger.read(Path(args.ledger)), hosts)
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(out.report, encoding='utf-8')
    result = {'hold': out.hold, 'why': out.why, 'put_back': out.put_back,
              'checks': {str(i): {'ok': r.ok, 'why': r.why, 'sha256': r.sha256} for i, r in out.checks.items()}}
    Path(args.result).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'gate: {"hold" if out.hold else "go"}, {len(out.put_back)} put back')
    return 0


def cmd_verdict(args) -> int:
    out = Path('temp') / 'verdict.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({'state': args.state, 'text': args.text.strip()}, ensure_ascii=False), encoding='utf-8')
    print(f'verdict: {args.state}')
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog='epg', description='TV guides keyed by worldwide-tv-logos channel IDs')
    p.add_argument('--sources', default=str(ROOT / 'sources'), help='folder of providers.toml and the country folders')
    p.add_argument('--rules', default=str(normalize.RULES), help='titles read by the normalisation')
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('sources', help='list the feeds')
    s.add_argument('--country', help='only the feeds that cover this country (two-letter code)')
    s.set_defaults(func=cmd_sources)
    sub.add_parser('grabs', help='the feeds read by an iptv-org grabber').set_defaults(func=cmd_grabs)
    g = sub.add_parser('grab', help='grab feeds of kind iptv-org with the grabbers of iptv-org/epg (Node.js 22)')
    g.add_argument('feeds', nargs='*', help='feed IDs, e.g. blue-ch')
    g.add_argument('--all', action='store_true', help='every grabbed feed (the workflow)')
    g.add_argument('--days', type=int, help='days ahead, instead of those of sources/providers.toml (a quick test)')
    g.add_argument('--out', default='grabbed', help='where `<feed id>.xml` is written (read by `epg run --grabbed`)')
    g.add_argument('--grabber', default=str(ROOT / 'grabber'), help='clone of iptv-org/epg at the pinned commit')
    g.set_defaults(func=cmd_grab)
    r = sub.add_parser('run', help='one pass: download, map, merge, publish')
    r.add_argument('--registry', default=config.REGISTRY_URL)
    r.add_argument('--archive', default='archive', help='past days: the daily releases, downloaded by the workflow')
    r.add_argument('--releases', default='releases', help='files of the daily releases, uploaded by the workflow')
    r.add_argument('--out', default='public', help='folder published to Cloudflare R2')
    r.add_argument('--grabbed', default='grabbed', help='guides written by the iptv-org grabbers, `<feed id>.xml`')
    r.add_argument('--cache',help='folder of downloaded files: reused when present (replay), saved otherwise')
    r.add_argument('--review', default='review', help='cases for the daily review (review.json), never published')
    r.add_argument('--inherit', default=str(derive.INHERIT), help='inherited guides (channel, from, kind, note)')
    r.set_defaults(func=cmd_run)
    c = sub.add_parser('check', help='freshness, coverage, size and feeds of a published folder')
    c.add_argument('--out', default='public')
    c.set_defaults(func=cmd_check)
    v = sub.add_parser('review', help="the day's cases to review -> temp/review/summary.md")
    v.add_argument('--data', default='review', help='folder of review.json (artifact of the last pass)')
    v.add_argument('--out', default='temp/review')
    v.add_argument('--previous', nargs='*', default=[],
                   help=f'folders of review.json of the passes before, newest first: a disagreement or a shift is a '
                        f'case once the last {review.PASSES} passes saw it')
    v.set_defaults(func=cmd_review)
    a = sub.add_parser('alias', help='set the channel of a guide channel (mapping/aliases.csv)')
    a.add_argument('source', help='feed ID, e.g. iptv-epg-fr')
    a.add_argument('guide_id')
    a.add_argument('channel', help='registry channel ID (ch_...), or none: the guide channel maps to nothing')
    a.add_argument('--proof', default='', help='the page that proves it (required for none), kept in '
                                               'mapping/proofs.csv')
    a.add_argument('--reason', default='', help='why, in a few words (required with a gate open)')
    a.add_argument('--case', default='', help='key of the case this settles (required with a gate open)')
    a.add_argument('--registry', default=config.REGISTRY_URL)
    a.set_defaults(func=cmd_alias)
    u = sub.add_parser('unalias', help='remove an alias of mapping/aliases.csv')
    u.add_argument('source')
    u.add_argument('guide_id')
    u.add_argument('--reason', default='')
    u.add_argument('--proof', default='', help='the page that proves it (required to remove a live alias)')
    u.add_argument('--case', default='', help='key of the case this settles (required with a gate open)')
    u.set_defaults(func=cmd_unalias)
    o = sub.add_parser('offset', help='set the time offset of a feed, in hours (0 removes it)')
    o.add_argument('feed')
    o.add_argument('hours', type=float)
    o.add_argument('--reason', default='')
    o.add_argument('--proof', default='', help='the page that proves it (the channel\'s own schedule)')
    o.add_argument('--case', default='', help='key of the case this settles (required with a gate open)')
    o.set_defaults(func=cmd_offset)
    m = sub.add_parser('missing', help='a guide channel of a channel not in the registry yet: database adds it')
    m.add_argument('feed')
    m.add_argument('guide_id')
    m.add_argument('--name', required=True, help='the channel name, as the channel itself writes it')
    m.add_argument('--country', required=True, help='two-letter code of the country it is made for')
    m.add_argument('--website', default='', help='the channel website, when it has one')
    m.add_argument('--parent', default='', help='an edition or a timeshift: the registry channel it is a version of')
    m.add_argument('--timeshift', type=int, default=0, help='a timeshift ("TF1 +1"): hours its --parent is shifted by')
    m.add_argument('--reason', default='')
    m.add_argument('--case', default='', help='key of the case this settles (required with a gate open)')
    m.add_argument('--registry', default=config.REGISTRY_URL)
    m.set_defaults(func=cmd_missing)
    d = sub.add_parser('dismiss', help=f'nothing to change for a case: not proposed again for {review.KEEP_DAYS} days')
    d.add_argument('key')
    d.add_argument('--reason', required=True)
    d.add_argument('--tried', action='append', default=[],
                   help='a page you opened for this case (repeat it): required for a doubt with a gate open')
    d.set_defaults(func=cmd_dismiss)
    f = sub.add_parser('find', help='registry channels by name, other name, iptv-org ID or our ID')
    f.add_argument('text')
    f.add_argument('--country')
    f.add_argument('--limit', type=int, default=20)
    f.add_argument('--registry', default=config.REGISTRY_URL)
    f.set_defaults(func=cmd_find)
    t = sub.add_parser('title', help='add a title read by the normalisation (rules/normalize.toml)')
    t.add_argument('kind', choices=['no_guide', 'off_air', 'no_desc'])
    t.add_argument('title')
    t.add_argument('--reason', default='')
    t.add_argument('--case', default='', help='key of the case this settles (required with a gate open)')
    t.set_defaults(func=cmd_title)
    st = sub.add_parser('settle', help='a case settled by editing a file (sources/, mapping/inherit.csv)')
    st.add_argument('case')
    st.add_argument('how', choices=sorted(set(ledger.SETTLE.values())))
    st.add_argument('--reason', required=True)
    st.add_argument('--proof', default='', help='the page that shows it (the new address of a feed...)')
    st.set_defaults(func=cmd_settle)
    pe = sub.add_parser('pending', help="the day's cases without a decision yet (fails when there are some)")
    pe.add_argument('--cases', default=str(ledger.CASES))
    pe.add_argument('--ledger', default=str(ledger.LEDGER))
    pe.set_defaults(func=cmd_pending)
    ga = sub.add_parser('gate', help='what of the review is merged: proofs checked, the rest put back (review.sh)')
    ga.add_argument('--cases', default=str(ledger.CASES))
    ga.add_argument('--ledger', default=str(ledger.LEDGER))
    ga.add_argument('--report', default='temp/review/report.md')
    ga.add_argument('--result', default='temp/review/gate.json')
    ga.set_defaults(func=cmd_gate)
    w = sub.add_parser('verdict', help='the reviewer decision: ready (merged) or hold (left open)')
    w.add_argument('state', choices=['ready', 'hold'])
    w.add_argument('text')
    w.set_defaults(func=cmd_verdict)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
