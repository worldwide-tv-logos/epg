"""Hooks of the unattended runs: do nothing unless a workflow opened a gate (temp/gate/kind, written before Claude
starts), so that @claude (claude.yml) and local sessions are never held.

Two ways to keep Claude working, because a run with a structured output (--json-schema) ends when Claude gives it,
whatever a Stop hook says:
- `output` (PreToolUse on StructuredOutput): refuse the final answer, Claude has to go on;
- `stop` (Stop): refuse to stop, for runs without a structured output.

Gates of .github/workflows/agent_smoke.yml: `smoke` refuses the structured output once, `smoke-stop` refuses the first
stop once. Every call is logged to temp/gate/hooks.log."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get('CLAUDE_PROJECT_DIR') or Path(__file__).resolve().parents[2])
GATE = ROOT / 'temp' / 'gate'
ASK = ('Gate check: before finishing, write the single word `continued` to temp/gate/after-block.txt, then finish '
       'again{} with continued_after_block set to true.')


def once(name: str) -> bool:
    """True the first time only."""
    flag = GATE / f'{name}-blocked'
    if flag.exists():
        return False
    flag.write_text('1', encoding='utf-8')
    return True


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
        reason = ASK.format(' with the structured output')
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                                 'permissionDecisionReason': reason}}))
    elif kind == 'smoke-stop' and event == 'stop' and once('stop'):
        print(json.dumps({'decision': 'block', 'reason': ASK.format('')}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ''))
