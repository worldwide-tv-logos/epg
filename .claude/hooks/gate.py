"""Hooks of the unattended runs: do nothing unless a workflow opened a gate (temp/gate/kind, written before Claude
starts), so that @claude (claude.yml) and local sessions are never held.

A run with a structured output (--json-schema) ends as soon as Claude gives it, whatever a Stop hook says (measured
on a runner, agent_smoke.yml): such a run is kept working by refusing the `StructuredOutput` tool (`output`).

Gate `review-guides` (review.yml):
- `output`: the final answer is refused while cases of the day have no decision (temp/review/cases.json against
  temp/decisions.jsonl, ledger.py), at most MAX_REFUSALS times (then the workflow's gate leaves them for later);
- `edit` (Edit, Write): the files the commands of the reviewer write (the mapping, the ledger, the day's cases) are
  never edited by hand; the decisions go through `uv run epg ...`.

Gates of agent_smoke.yml: `smoke` refuses the structured output once, `smoke-stop` refuses the first stop once.
Every call is logged to temp/gate/hooks.log."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get('CLAUDE_PROJECT_DIR') or Path(__file__).resolve().parents[2])
GATE = ROOT / 'temp' / 'gate'
# below the CLI's own limit of structured outputs refused (5: the run then ends with
# error_max_structured_output_retries and no answer, measured on worldwide-tv-logos/database, 2026-12-07)
MAX_REFUSALS = 3
ASK = ('Gate check: before finishing, write the single word `continued` to temp/gate/after-block.txt, then finish '
       'again{} with continued_after_block set to true.')
PROTECTED = {'review-guides': ('mapping/aliases.csv', 'mapping/proofs.csv', 'mapping/reviewed.csv',
                               'mapping/missing.csv', 'rules/normalize.toml', 'temp/decisions.jsonl',
                               'temp/review/', 'temp/gate/', '.claude/', '.github/')}
CASES = {'review-guides': ('temp/review/cases.json', 'temp/decisions.jsonl')}


def once(name: str) -> bool:
    """True the first time only."""
    flag = GATE / f'{name}-blocked'
    if flag.exists():
        return False
    flag.write_text('1', encoding='utf-8')
    return True


def deny(reason: str) -> None:
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                             'permissionDecisionReason': reason}}))


def pending(kind: str) -> list[str]:
    cases_path, ledger_path = (ROOT / p for p in CASES[kind])
    if not cases_path.is_file():
        return []
    keys = [c['key'] for c in json.loads(cases_path.read_text(encoding='utf-8'))]
    done = set()
    if ledger_path.is_file():
        done = {json.loads(line)['case'] for line in ledger_path.read_text(encoding='utf-8').splitlines()
                if line.strip()}
    return [k for k in keys if k not in done]


def relative(path: str) -> str:
    try:
        return Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.replace(chr(92), '/')


def main(event: str) -> int:
    kind_file = GATE / 'kind'
    if not kind_file.is_file():
        return 0
    kind = kind_file.read_text(encoding='utf-8').strip()
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = {}
    with open(GATE / 'hooks.log', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'event': event, 'kind': kind, 'env_gate': os.environ.get('AGENT_GATE', ''),
                             'input': data}, ensure_ascii=False) + '\n')
    if kind == 'smoke' and event == 'output' and once('output'):
        deny(ASK.format(' with the structured output'))
    elif kind == 'smoke-stop' and event == 'stop' and once('stop'):
        print(json.dumps({'decision': 'block', 'reason': ASK.format('')}))
    elif kind in CASES and event == 'output':
        left = pending(kind)
        count = GATE / 'output-refusals'
        n = int(count.read_text(encoding='utf-8')) if count.is_file() else 0
        if left and n < MAX_REFUSALS:
            count.write_text(str(n + 1), encoding='utf-8')
            deny(f'{len(left)} case(s) of the day have no decision yet: {", ".join(left[:40])}'
                 + (' ...' if len(left) > 40 else '') + '. Settle each one (a command with --case <key>, or '
                 '`dismiss <key> --reason "doubt: ..."`), then give the structured output again.')
    elif kind in PROTECTED and event == 'edit':
        path = relative((data.get('tool_input') or {}).get('file_path', ''))
        if any(path == p or (p.endswith('/') and path.startswith(p)) for p in PROTECTED[kind]):
            deny(f'{path} is written by the commands of the reviewer only (`uv run epg alias|unalias|offset|missing|'
                 'dismiss|title|settle ... --case <key>`), so that every change is tied to a case and checked.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ''))
