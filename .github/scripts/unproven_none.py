"""Aliases set to `none` by the daily review without a proof page are put back as they are on main.

usage: unproven_none.py <aliases.csv> <aliases of main> <proofs.csv>

A row of aliases.csv that maps a guide channel to `none` while main does not (a new row, or a changed one) needs a
row of proofs.csv for the same guide channel, channel `none`, with an http(s) address (`epg alias ... none --proof`).
Without it the row is put back as on main (or removed when main has none). Prints `source,guide_id` of each one put
back; aliases.csv is rewritten only when there is one."""
import csv
import sys
from pathlib import Path


def read(path: Path) -> dict[tuple[str, str], str]:
    if not path.is_file():
        return {}
    with path.open(encoding='utf-8', newline='') as f:
        return {(r['source'], r['guide_id']): r['channel'] for r in csv.DictReader(f)}


def proven(path: Path) -> set[tuple[str, str]]:
    if not path.is_file():
        return set()
    with path.open(encoding='utf-8', newline='') as f:
        return {(r['source'], r['guide_id']) for r in csv.DictReader(f)
                if r['channel'] == 'none' and r['proof'].startswith(('http://', 'https://'))}


def put_back(aliases: Path, main: Path, proofs: Path) -> list[tuple[str, str]]:
    rows, before, ok = read(aliases), read(main), proven(proofs)
    bad = sorted(k for k, c in rows.items() if c == 'none' and before.get(k) != 'none' and k not in ok)
    if not bad:
        return []
    for k in bad:
        if k in before:
            rows[k] = before[k]
        else:
            del rows[k]
    with aliases.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['source', 'guide_id', 'channel'])
        w.writerows([s, g, c] for (s, g), c in sorted(rows.items()))
    return bad


if __name__ == '__main__':
    for source, guide_id in put_back(*(Path(a) for a in sys.argv[1:4])):
        print(f'{source},{guide_id}')
