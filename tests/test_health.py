import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
import health  # noqa: E402


def days(first: str, last: str) -> list[str]:
    a, b = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def test_lost_channels_are_listed_by_country_matches_only_channels_are_not():
    index = {'channels': {
        'ch_sport1': {'country': 'fr', 'name': 'Canal+ Sport 1', 'days': days('2026-12-02', '2026-12-06')},
        'ch_sport2': {'country': 'fr', 'name': 'Canal+ Sport 2', 'days': days('2026-12-02', '2026-12-06')},
        'ch_tf1': {'country': 'fr', 'name': 'TF1', 'days': days('2026-12-02', '2026-12-16')},
        'ch_multi': {'country': 'fr', 'name': 'MultiSports 1', 'days': ['2026-12-03', '2026-12-06']},
        'ch_old': {'country': 'de', 'name': 'Old', 'days': days('2026-11-20', '2026-12-01')},
        'ch_bfm': {'country': 'be', 'name': 'BX1', 'days': days('2026-12-02', '2026-12-08')},
    }}
    out = health.lost(index, dt.date(2026, 12, 9))
    assert len(out) == 2 and out[0].startswith('- **fr**: 2 channel(s)') and out[1].startswith('- **be**: 1')
    assert 'Canal+ Sport 1 (`ch_sport1`, last 12-06)' in out[0]
    assert 'TF1' not in out[0] and 'MultiSports' not in out[0]
    assert health.lost(index, dt.date(2026, 12, 12)) == []                          # listed three days
    assert health.lost(index, dt.date(2026, 12, 11)) == ['- **be**: 1 channel(s) lost their guide (programmes every '
                                                        'day, then none): BX1 (`ch_bfm`, last 12-08)']
