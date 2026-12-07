"""What of the daily review gets merged (`epg gate`, run by .github/scripts/review.sh after Claude), decided by code
and not by the reviewer. Against HEAD (main), in this order:

1. proofs: every decision of class B has its page checked (proofs.py); a failed one is put back;
2. traceability: every row changed in mapping/aliases.csv, mapping/reviewed.csv and mapping/missing.csv, and every
   file changed in sources/, rules/ and mapping/inherit.csv, comes from a decision of the ledger that still stands;
   anything else is put back as on main;
3. circuit breaker: more than MAX_B decisions of class B standing: nothing is merged (`hold`, label needs-human);
4. report: the table of the decisions (case, action, proof, check), the cases left without a decision (they come
   back at a later review) and what was put back, for the pull request. The reviewer's notes come after it."""
from __future__ import annotations

import csv
import io
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from worldwide_tv_epg import ledger, proofs

MAX_B = 10
ALIASES = 'mapping/aliases.csv'
PROOFS = 'mapping/proofs.csv'
REVIEWED = 'mapping/reviewed.csv'
MISSING = 'mapping/missing.csv'
INHERIT = 'mapping/inherit.csv'
RULES = 'rules/normalize.toml'


@dataclass
class Outcome:
    hold: bool = False
    why: str = ''
    put_back: list[str] = field(default_factory=list)
    checks: dict[int, proofs.Result] = field(default_factory=dict)
    standing: list[int] = field(default_factory=list)
    report: str = ''


def _git(root: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True, text=True,
                          encoding='utf-8').stdout


def _head(root: Path, path: str) -> str | None:
    try:
        return _git(root, 'show', f'HEAD:{path}')
    except subprocess.CalledProcessError:
        return None


def _rows(text: str | None) -> tuple[list[str], list[dict]]:
    if not text:
        return [], []
    r = csv.DictReader(io.StringIO(text))
    return list(r.fieldnames or []), list(r)


def _write(root: Path, path: str, fields: list[str], rows: list[dict]) -> None:
    out = io.StringIO()
    w = csv.DictWriter(out, fields, lineterminator='\n', extrasaction='ignore')
    w.writeheader()
    w.writerows(rows)
    (root / path).write_text(out.getvalue(), encoding='utf-8')


def changed_files(root: Path) -> list[str]:
    """Files changed against HEAD (tracked or new) under mapping/, rules/ and sources/."""
    out = _git(root, 'status', '--porcelain', '--untracked-files=all', '--', 'mapping', 'rules', 'sources')
    return sorted(line[3:].strip().strip('"') for line in out.splitlines() if line.strip())


def _feeds_of(text: str) -> set[str]:
    return set(re.findall(r'^id = "([^"]+)"', text, re.M))


def run(root: Path, cases: dict[str, dict], decisions: list[dict], feed_hosts: dict[str, str],
        fetcher=proofs.fetch, max_b: int = MAX_B) -> Outcome:
    """`feed_hosts`: feed ID -> host of its address (a proof on it is refused)."""
    root = Path(root)
    out = Outcome()
    for i, d in enumerate(decisions):
        if d.get('class') != 'B':
            continue
        case = cases.get(d['case'], {})
        hosts = {feed_hosts[f] for f in case.get('feeds', []) + [d.get('feed') or ''] if feed_hosts.get(f)}
        out.checks[i] = proofs.check(d.get('proof', ''), case.get('terms', []), hosts, fetcher)
    out.standing = [i for i, d in enumerate(decisions) if d['case'] in cases and (i not in out.checks
                                                                                 or out.checks[i].ok)]
    standing = [decisions[i] for i in out.standing]
    files = changed_files(root)

    # aliases, row by row: the last standing decision on a guide channel must give its current value
    fields, main_rows = _rows(_head(root, ALIASES))
    _, cur_rows = _rows((root / ALIASES).read_text(encoding='utf-8')) if (root / ALIASES).is_file() else ([], [])
    main = {(r['source'], r['guide_id']): r['channel'] for r in main_rows}
    cur = {(r['source'], r['guide_id']): r['channel'] for r in cur_rows}
    last: dict[tuple[str, str], dict] = {}
    for d in standing:
        if d['action'] in ('alias', 'unalias') and d.get('target'):
            last[tuple(d['target'])] = d
    fixed = dict(cur)
    for key in sorted(set(main) | set(cur)):
        if main.get(key) == cur.get(key):
            continue
        d = last.get(key)
        explained = d is not None and ((d['action'] == 'alias' and d['value'] == cur.get(key))
                                       or (d['action'] == 'unalias' and key not in cur))
        if not explained:
            if key in main:
                fixed[key] = main[key]
            else:
                fixed.pop(key, None)
            out.put_back.append(f'{key[0]} {key[1]}: {cur.get(key, "(removed)")} put back to '
                                f'{main.get(key, "(no alias)")}')
    if fixed != cur:
        _write(root, ALIASES, fields or ['source', 'guide_id', 'channel'],
               [{'source': s, 'guide_id': g, 'channel': c} for (s, g), c in sorted(fixed.items())])
        # the proof rows of the guide channels put back, as on main
        pf, pmain = _rows(_head(root, PROOFS))
        if (root / PROOFS).is_file():
            pf2, pcur = _rows((root / PROOFS).read_text(encoding='utf-8'))
            back = {k for k in set(main) | set(cur) if fixed.get(k) != cur.get(k)}
            keep = [r for r in pcur if (r['source'], r['guide_id']) not in back]
            keep += [r for r in pmain if (r['source'], r['guide_id']) in back]
            _write(root, PROOFS, pf2 or pf, sorted(keep, key=lambda r: (r['source'], r['guide_id'])))

    # reviewed.csv and missing.csv: the rows added must come from a dismiss / missing decision
    dismissed = {d['case'] for d in standing if d['action'] == 'dismiss'}
    missing = {tuple(d['target']) for d in standing if d['action'] == 'missing' and d.get('target')}
    # rows compared by their key, never as whole rows: a command may rewrite the file with more columns (missing.csv
    # gained `parent` and `timeshift`), and main's rows must then stay
    for path, key, ok in ((REVIEWED, lambda r: r['key'], lambda r: r['key'] in dismissed),
                          (MISSING, lambda r: (r['feed'], r['guide_id']),
                           lambda r: (r['feed'], r['guide_id']) in missing)):
        if path not in files:
            continue
        mf, mrows = _rows(_head(root, path))
        cf, crows = _rows((root / path).read_text(encoding='utf-8'))
        main_rows = {key(r): r for r in mrows}
        keep, dropped, restored = [], 0, 0
        for r in crows:
            if ok(r):
                keep.append(r)
            elif key(r) in main_rows:
                keep.append(main_rows[key(r)])          # as on main (a change without a decision put back)
                restored += main_rows[key(r)] != {f: v for f, v in r.items() if f in main_rows[key(r)]}
            else:
                dropped += 1
        seen = {key(r) for r in keep}
        lost = [r for k, r in main_rows.items() if k not in seen]
        keep += lost
        if dropped or restored or lost:
            out.put_back.append(f'{path}: {dropped} row(s) without a decision removed, {restored + len(lost)} '
                                'row(s) of main put back')
            _write(root, path, cf or mf, sorted(keep, key=lambda r: str(key(r))) if path == REVIEWED else keep)

    # whole files: sources/ (an offset or a fix of one of their feeds), inherit.csv, rules
    offsets = {d['feed'] for d in standing if d['action'] == 'offset'}
    settled = {d['feed'] for d in standing if d['action'] == 'settle' and d['value'] == 'fixed' and d.get('feed')}
    inherited = any(d['action'] == 'settle' and d['value'] == 'inherited' for d in standing)
    titles = any(d['action'] == 'title' for d in standing)
    for path in files:
        if path in (ALIASES, PROOFS, REVIEWED, MISSING):
            continue
        if path.startswith('sources/'):
            p = root / path
            feeds = _feeds_of(p.read_text(encoding='utf-8')) if p.is_file() else set()
            ok = bool(feeds & (offsets | settled))
        else:
            ok = (path == INHERIT and inherited) or (path == RULES and titles)
        if not ok:
            if _head(root, path) is None:
                (root / path).unlink(missing_ok=True)
            else:
                _git(root, 'checkout', 'HEAD', '--', path)
            out.put_back.append(f'{path}: changed without a decision that stands, put back as on main')

    b = [d for d in standing if d.get('class') == 'B']
    if len(b) > max_b:
        out.hold = True
        out.why = (f'{len(b)} decisions that take something away (more than {max_b}): a maintainer looks before '
                   'anything is merged')
    out.report = report(cases, decisions, out)
    return out


def _cell(text) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).replace('|', '/')[:80]


def report(cases: dict[str, dict], decisions: list[dict], out: Outcome) -> str:
    lines = ['### Decisions', '', '| Case | Action | On | Value | Class | Proof | Check | Reason |',
             '|---|---|---|---|---|---|---|---|']
    for i, d in enumerate(decisions):
        on = ' '.join(d['target']) if d.get('target') else d.get('feed') or ''
        check = out.checks[i] if i in out.checks else None
        state = ('ok' if check.ok else f'**put back**: {check.why}') if check else ''
        if d['case'] not in cases:
            state = '**not a case of the day**'
        lines.append(f'| `{d["case"]}` | {d["action"]} | {_cell(on)} | {_cell(d.get("value"))} | {d.get("class")} '
                     f'| {_cell(d.get("proof"))} | {_cell(state)} | {_cell(d.get("reason"))} |')
    left = ledger.pending(cases, decisions)
    lines += ['', f'{len(decisions)} decisions on {len(cases) - len(left)} of {len(cases)} cases.']
    if left:
        lines += ['', '### Cases without a decision (back at a later review)', '',
                  ', '.join(f'`{k}`' for k in left)]
    if out.put_back:
        lines += ['', '### Put back as on main', ''] + [f'- {x}' for x in out.put_back]
    if out.hold:
        lines += ['', f'**Not merged**: {out.why}.']
    return '\n'.join(lines) + '\n'
