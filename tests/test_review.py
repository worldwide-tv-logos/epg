import json
from datetime import UTC, date, datetime, timedelta

from conftest import CHANNELS

from worldwide_tv_epg import cli, review
from worldwide_tv_epg.model import Guide, Programme
from worldwide_tv_epg.pipeline import consistency, mapping
from worldwide_tv_epg.sources import Feed

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def hours(titles: list[str], n: int = 30) -> list[Programme]:
    t = NOW
    out = []
    for i in range(n):
        out.append(Programme(t, t + timedelta(hours=1), titles[i % len(titles)]))
        t += timedelta(hours=1)
    return out


def feed(fid: str) -> Feed:
    return Feed(fid, 'https://x', ('fr',), 'fr', fid, fid, 'xmltv', 1, 'main', 0.0)


def test_candidates_of_an_unmapped_guide_channel_by_a_loose_name(reg):
    names = review.Names(reg)
    found = names.candidates('FR - France 2 Direct', ('fr',))
    assert found[0]['channel'] == 'ch_fr2' and found[0]['score'] >= review.CANDIDATES
    assert names.candidates('Something Else', ('fr',)) == []
    assert names.candidates('TV', ('fr',)) == []                       # a common word alone finds nothing


def test_the_cases_of_a_pass(reg):
    a, b = feed('xmltvfr'), feed('iptv-epg-fr')
    shows = [f'Show {i}' for i in range(12)]
    ga = Guide(names={'F2': ['France 2'], 'o': ['Old'], 'f2d': ['France 2 Direct'], 'filler': ['France 2 Extra']},
               programmes={'F2': hours(shows), 'o': hours(shows), 'f2d': hours(shows),
                           'filler': hours(['France 2 Extra'])})
    gb = Guide(names={'Deux.fr': ['Deux']}, programmes={'Deux.fr': hours([f'Autre {i}' for i in range(12)])})
    mapped = {a.id: mapping.feed_mapping(reg, a, ga), b.id: mapping.feed_mapping(reg, b, gb)}
    candidates = {'ch_fr2': {a.id: ga.programmes['F2'], b.id: gb.programmes['Deux.fr']}}
    pairs = consistency.check(candidates, {'ch_fr2': a.id}, NOW)
    cases = review.collect(reg, [(a, ga), (b, gb)], mapped, candidates, pairs, NOW)
    d = cases['disagreements'][0]
    assert (d['key'], d['chosen_ids'], d['other_ids']) == ('d:ch_fr2:xmltvfr:iptv-epg-fr', ['F2 (name)'],
                                                           ['Deux.fr (alias)'])
    assert d['table'][0][1:] == ['Show 1', 'Autre 1'] and len(d['table']) == review.TABLE_HOURS
    assert [u['guide_id'] for u in cases['unmapped']] == ['f2d']       # the filler has no real guide
    assert cases['closed'][0]['channel'] == 'ch_old' and mapped[a.id]['closed'] == {'o': 'ch_old'}


def test_the_day_leaves_out_dismissed_cases_and_puts_target_countries_first(tmp_path):
    u = [{'key': f'u:f:{cc}', 'feed': 'f', 'guide_id': cc, 'name': cc, 'countries': [cc], 'programmes': [],
          'candidates': [{'channel': 'ch_x', 'name': 'X', 'country': cc, 'score': 0.7}]} for cc in ('zz', 'us', 'fr')]
    path = tmp_path / 'reviewed.csv'
    review.dismiss('u:f:us', 'not in the registry', date(2026, 12, 1), path)
    day = review.select({'disagreements': [], 'unmapped': u}, review.read_reviewed(path), date(2026, 12, 2))
    assert [x['guide_id'] for x in day['unmapped']] == ['fr', 'zz']
    later = review.select({'disagreements': [], 'unmapped': u}, review.read_reviewed(path), date(2027, 6, 1))
    assert [x['guide_id'] for x in later['unmapped']] == ['fr', 'us', 'zz']          # back after KEEP_DAYS
    assert '### U1. `fr`' in review.summary(day)


def test_the_commands_of_the_reviewer(tmp_path, monkeypatch, capsys):
    aliases = tmp_path / 'aliases.csv'
    aliases.write_text('source,guide_id,channel\nb,x,ch_fr2\n', encoding='utf-8')
    rules = tmp_path / 'normalize.toml'
    rules.write_text('no_guide = [\n    "No Data",\n]\n\noff_air = [\n    "Off air",\n]\n', encoding='utf-8')
    monkeypatch.setattr(mapping, 'ALIASES', aliases)
    monkeypatch.setattr(review, 'REVIEWED', tmp_path / 'reviewed.csv')
    monkeypatch.setattr(cli, '_registry', lambda args: CHANNELS)
    monkeypatch.chdir(tmp_path)
    assert cli.main(['alias', 'a', 'G', 'ch_tf1']) == 0
    assert cli.main(['alias', 'b', 'x', 'none']) == 0
    assert cli.main(['alias', 'a', 'H', 'ch_old']) == 1                 # a closed channel is refused
    assert aliases.read_text(encoding='utf-8') == 'source,guide_id,channel\na,G,ch_tf1\nb,x,none\n'
    assert cli.main(['dismiss', 'u:a:Z', '--reason', 'not in the registry']) == 0
    assert 'u:a:Z' in review.read_reviewed(tmp_path / 'reviewed.csv')
    assert cli.main(['--rules', str(rules), 'title', 'no_guide', 'Pas de programme', '--reason', 'seen in x']) == 0
    assert '    "Pas de programme",  # seen in x\n]' in rules.read_text(encoding='utf-8')
    capsys.readouterr()
    assert cli.main(['find', 'france 3', '--country', 'fr']) == 0
    assert 'ch_f3a' in capsys.readouterr().out
    assert cli.main(['verdict', 'ready', 'all done']) == 0
    assert json.loads((tmp_path / 'temp' / 'verdict.json').read_text(encoding='utf-8'))['state'] == 'ready'
