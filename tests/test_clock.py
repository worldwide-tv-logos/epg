import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
import clock  # noqa: E402

UTC = dt.UTC
NOW = dt.datetime(2026, 12, 3, 16, 40, tzinfo=UTC)          # a Thursday


def t(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_last_and_next_slots():
    assert clock.last_slot({'daily': '03:00'}, NOW) == t('2026-12-03 03:00')
    assert clock.last_slot({'daily': '18:00'}, NOW) == t('2026-12-02 18:00')
    assert clock.last_slot({'weekly': 'wed 04:00'}, NOW) == t('2026-12-02 04:00')
    assert clock.last_slot({'weekly': 'thu 04:00'}, NOW) == t('2026-12-03 04:00')
    assert clock.last_slot({'weekly': 'fri 04:00'}, NOW) == t('2026-11-27 04:00')
    assert clock.last_slot({'every_hours': 3, 'at': '00:45'}, NOW) == t('2026-12-03 15:45')
    assert clock.last_slot({'every_hours': 6, 'at': '00:17'}, NOW) == t('2026-12-03 12:17')
    assert clock.last_slot({'monthly': '1 07:00'}, NOW) == t('2026-12-01 07:00')
    assert clock.last_slot({'monthly': '5 07:00'}, NOW) == t('2026-11-05 07:00')
    assert clock.next_slot({'every_hours': 3, 'at': '00:45'}, NOW) == t('2026-12-03 18:45')
    assert clock.next_slot({'weekly': 'sun 04:00'}, NOW) == t('2026-12-06 04:00')


def run(when: str, title: str = 'x', conclusion: str = 'success') -> dict:
    return {'createdAt': when + 'Z', 'displayTitle': title, 'conclusion': conclusion, 'status': 'completed'}


def test_a_workflow_is_due_when_it_did_not_start_since_its_last_slot():
    daily = {'daily': '03:00'}
    assert clock.due(daily, [run('2026-12-02T11:00:00')], NOW)                    # yesterday's run only
    assert not clock.due(daily, [run('2026-12-03T05:00:00')], NOW)                # late but started
    assert clock.due(daily, [run('2026-12-03T05:00:00', conclusion='cancelled')], NOW)
    assert clock.due(daily, [], NOW)
    hunt = {'weekly': 'wed 04:00', 'title': '(hunt)'}
    runs = [run('2026-12-03T03:16:00', 'harvest (harvest)'), run('2026-11-26T04:00:00', 'harvest (hunt)')]
    assert clock.due(hunt, runs, NOW)                                             # the harvest is another mode
    assert not clock.due(hunt, [run('2026-12-03T03:16:00', 'harvest')], NOW)      # a run before run-name was set


def test_a_running_workflow_is_never_started_again_and_a_publication_has_an_age():
    daily = {'daily': '03:00'}
    waiting = dict(run('2026-12-03T17:47:00'), status='pending')
    assert not clock.due(daily, [waiting, run('2026-12-01T03:00:00')], NOW)       # it would cancel the waiting run
    hunting = dict(run('2026-12-03T10:00:00', 'harvest (hunt)'), status='in_progress')
    harvest = {'weekly': 'thu 04:00', 'title': '(harvest)'}
    assert clock.due(harvest, [hunting, run('2026-11-26T04:00:00', 'harvest (harvest)')], NOW)  # another mode runs
    passes = {'every_hours': 1, 'at': '00:17', 'older_than': {'url': 'x', 'hours': 5.5}}
    assert clock.due(passes, [run('2026-12-03T16:00:00')], NOW, age=lambda url, now: 6.1)
    assert not clock.due(passes, [], NOW, age=lambda url, now: 1.7)


def test_one_clock_at_a_time():
    runs = [{'status': 'in_progress', 'databaseId': 1}, {'status': 'in_progress', 'databaseId': 2},
            {'status': 'completed', 'databaseId': 3}]
    assert clock.alive(runs, '2', '1') == []                    # itself, and the clock that started it (ending)
    assert clock.alive(runs, '2', '') == [runs[0]]              # another chain: this start does nothing


def test_the_clock_lists_workflows_of_this_repository():
    specs = json.loads((ROOT / '.github' / 'clock.json').read_text(encoding='utf-8'))
    for spec in specs:
        assert (ROOT / '.github' / 'workflows' / spec['workflow']).is_file()
        clock.last_slot(spec, NOW)
