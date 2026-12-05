import gzip
import json
from datetime import UTC, datetime, timedelta

from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.pipeline import derive, mapping, window
from worldwide_tv_epg.publish import files

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
END = NOW + timedelta(days=7)


def prog(hours: float, title: str = 'P', length: float = 1) -> Programme:
    start = NOW + timedelta(hours=hours)
    return Programme(start=start, stop=start + timedelta(hours=length), title=title)


def registry(*extra: dict):
    channels = [{'id': 'ch_tf1', 'name': 'TF1', 'country': 'fr', 'status': 'active'},
                {'id': 'ch_tf1p1', 'name': 'TF1 +1', 'country': 'fr', 'status': 'active', 'parent': 'ch_tf1',
                 'timeshift': 1},
                {'id': 'ch_f3', 'name': 'France 3', 'country': 'fr', 'status': 'active'},
                {'id': 'ch_f3az', 'name': "France 3 Cote d'Azur", 'country': 'fr', 'status': 'active',
                 'parent': 'ch_f3'},
                {'id': 'ch_old', 'name': 'Old', 'country': 'fr', 'status': 'closed'}, *extra]
    return mapping.build({'channels': channels})


def test_a_timeshift_gets_its_parents_guide_shifted():
    reg = registry()
    rules, problems = derive.rules(reg, [])
    assert problems == [] and rules == [derive.Rule('ch_tf1p1', 'ch_tf1', 'timeshift', 1)]
    progs = {'ch_tf1': [prog(-2, 'late show'), prog(0, 'news')]}
    applied = derive.apply(progs, set(), rules, NOW, END)
    assert applied['ch_tf1p1'].info() == {'from': 'ch_tf1', 'timeshift': 1}
    assert [(p.title, p.start) for p in progs['ch_tf1p1']] == [('late show', NOW - timedelta(hours=1)),
                                                                ('news', NOW + timedelta(hours=1))]


def test_an_own_guide_always_wins():
    rules, _ = derive.rules(registry(), [])
    progs = {'ch_tf1': [prog(0, 'news')], 'ch_tf1p1': [prog(1, 'own')]}
    assert derive.apply(progs, {'ch_tf1p1'}, rules, NOW, END) == {}
    assert progs['ch_tf1p1'][0].title == 'own'
    # a parent with nothing in the coming days gives nothing
    progs = {'ch_tf1': [prog(-30, 'old')]}
    assert derive.apply(progs, set(), rules, NOW, END) == {} and 'ch_tf1p1' not in progs


def test_inherited_guides_same_and_approx_and_chains():
    extra = {'id': 'ch_f3azp1', 'name': "France 3 Cote d'Azur +1", 'country': 'fr', 'status': 'active',
             'parent': 'ch_f3az', 'timeshift': 1}
    rules, problems = derive.rules(registry(extra), [{'channel': 'ch_f3az', 'from': 'ch_f3', 'kind': 'approx'}])
    assert problems == []
    progs = {'ch_f3': [prog(0, 'national')]}
    applied = derive.apply(progs, set(), rules, NOW, END)
    assert applied['ch_f3az'].info() == {'from': 'ch_f3', 'kind': 'approx'}
    assert progs['ch_f3az'][0].approx and progs['ch_f3az'][0].to_dict()['approx'] is True
    assert progs['ch_f3azp1'][0].start == NOW + timedelta(hours=1) and progs['ch_f3azp1'][0].approx
    assert 'approx' not in progs['ch_f3'][0].to_dict()
    assert Programme.from_dict(progs['ch_f3az'][0].to_dict()).approx


def test_bad_rules_are_reported_and_left_out():
    bad = {'id': 'ch_bad', 'name': 'Bad +1', 'country': 'fr', 'status': 'active', 'parent': 'ch_old', 'timeshift': 1}
    rows = [{'channel': 'ch_f3az', 'from': 'ch_f3', 'kind': 'guess'},
            {'channel': 'ch_f3az', 'from': 'ch_old', 'kind': 'same'},
            {'channel': 'ch_tf1p1', 'from': 'ch_f3', 'kind': 'same'},
            {'channel': 'ch_tf1', 'from': 'ch_f3', 'kind': 'same'},
            {'channel': 'ch_f3', 'from': 'ch_tf1', 'kind': 'same'}]
    rules, problems = derive.rules(registry(bad), rows)
    text = '\n'.join(problems)
    for needle in ('not an active channel', 'kind `guess`', 'already derived', 'derivation loop'):
        assert needle in text, needle
    assert [r.channel for r in rules] == ['ch_tf1p1']


def test_the_published_files_say_where_a_derived_guide_comes_from(tmp_path):
    reg = registry()
    rules, _ = derive.rules(reg, [])
    days = window.days(NOW.date(), 1, 1)
    combined = window.combine(window.by_day({'ch_tf1': [prog(-13, 'yesterday'), prog(0, 'news')]}), {}, days)
    whole = window.flatten(combined)
    applied = derive.apply(whole, set(), rules, NOW, NOW + timedelta(days=1))
    window.replace_channels(combined, {cid: whole[cid] for cid in applied})
    derived = {cid: r.info() for cid, r in applied.items()}
    index = files.write(tmp_path / 'out', tmp_path / 'rel', reg, combined, {'ch_tf1': 'feed', 'ch_tf1p1': 'derived'},
                        NOW, derived)
    assert index['channels']['ch_tf1p1']['derived'] == {'from': 'ch_tf1', 'timeshift': 1}
    assert index['channels']['ch_tf1p1']['source'] == 'derived' and 'derived' not in index['channels']['ch_tf1']
    today = json.loads((tmp_path / 'out' / 'fr' / f'{NOW.date()}.json').read_text(encoding='utf-8'))
    entry = next(c for c in today['channels'] if c['id'] == 'ch_tf1p1')
    assert entry['derived'] == {'from': 'ch_tf1', 'timeshift': 1}
    # 23:00 of the previous day on TF1 is midnight on TF1 +1: today's guide starts with it
    assert [p['title'] for p in entry['programmes']] == ['yesterday', 'news']
    xml = gzip.decompress((tmp_path / 'out' / 'fr' / f'{NOW.date()}.xml.gz').read_bytes()).decode()
    assert '<!-- guide of ch_tf1 shifted by 1 h -->' in xml


def test_inherit_csv_is_well_formed():
    with derive.INHERIT.open(encoding='utf-8', newline='') as f:
        assert f.readline().strip() == 'channel,from,kind,note'
    rows = derive.read_inherit()
    assert all(r['kind'] in derive.KINDS and r['channel'].startswith('ch_') and r['from'].startswith('ch_')
               for r in rows)
    assert len({r['channel'] for r in rows}) == len(rows)
