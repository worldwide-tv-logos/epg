"""Hooks of the unattended runs: does nothing unless a workflow opened a gate (temp/gate/kind, written before Claude
starts), so that @claude (claude.yml) and local sessions are never held.

Gate `smoke` (.github/workflows/agent_smoke.yml): every call is logged to temp/gate/hooks.log, and the first stop is
blocked once, to show that a Stop hook keeps Claude working on a GitHub runner."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get('CLAUDE_PROJECT_DIR') or Path(__file__).resolve().parents[2])
GATE = ROOT / 'temp' / 'gate'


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
    if kind == 'smoke' and event == 'stop':
        blocked = GATE / 'stop-blocked'
        if not blocked.exists():
            blocked.write_text('1', encoding='utf-8')
            print(json.dumps({'decision': 'block', 'reason': (
                'Gate check: before finishing, write the single word `continued` to temp/gate/after-stop.txt, '
                'then finish again with the same structured output and continued_after_stop set to true.')}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ''))
