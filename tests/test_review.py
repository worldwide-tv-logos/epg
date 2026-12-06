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
    monkeypatch.setattr(review, 'PROOFS', tmp_path / 'proofs.csv')
    monkeypatch.setattr(cli, '_registry', lambda args: CHANNELS)
    monkeypatch.chdir(tmp_path)
    assert cli.main(['alias', 'a', 'G', 'ch_tf1']) == 0
    assert cli.main(['alias', 'b', 'x', 'none']) == 1                   # none without a proof page is refused
    assert cli.main(['alias', 'b', 'x', 'none', '--proof', 'seen in the feed']) == 1      # a page, not a text
    assert cli.main(['alias', 'b', 'x', 'none', '--proof', 'https://tv.example/schedule']) == 0
    assert cli.main(['alias', 'a', 'H', 'ch_old']) == 1                 # a closed channel is refused
    assert aliases.read_text(encoding='utf-8') == 'source,guide_id,channel\na,G,ch_tf1\nb,x,none\n'
    assert review.read_proofs()[('b', 'x')]['proof'] == 'https://tv.example/schedule'
    assert cli.main(['dismiss', 'u:a:Z', '--reason', 'not in the registry']) == 0
    assert 'u:a:Z' in review.read_reviewed(tmp_path / 'reviewed.csv')
    assert cli.main(['--rules', str(rules), 'title', 'no_guide', 'Pas de programme', '--reason', 'seen in x']) == 0
    assert '    "Pas de programme",  # seen in x\n]' in rules.read_text(encoding='utf-8')
    capsys.readouterr()
    assert cli.main(['find', 'france 3', '--country', 'fr']) == 0
    assert 'ch_f3a' in capsys.readouterr().out
    assert cli.main(['verdict', 'ready', 'all done']) == 0
    assert json.loads((tmp_path / 'temp' / 'verdict.json').read_text(encoding='utf-8'))['state'] == 'ready'


def test_failed_feeds_dead_aliases_and_feeds_shifted(reg):
    # epgshare01-fr is an hour early against xmltvfr and iptv-epg-fr; xmltvfr is shifted against epgshare01-fr only
    pairs = [consistency.Pair(f'ch_{i}', 'xmltvfr', 'epgshare01-fr', 2, 40, 1) for i in range(3)]
    pairs += [consistency.Pair(f'ch_{i}', 'iptv-epg-fr', 'epgshare01-fr', 2, 40, 1) for i in range(3, 5)]
    pairs.append(consistency.Pair('ch_5', 'xmltvfr', 'epgshare01-fr', 38, 40, 0))
    pairs += [consistency.Pair(f'ch_{i}', 'xmltvfr', 'iptv-epg-fr', 38, 40, 0) for i in range(6, 9)]
    shifts = review.shifted_feeds(pairs, {})
    assert [(s['feed'], s['hours'], s['shifted'], s['shared'], s['against']) for s in shifts] == [
        ('epgshare01-fr', 1, 5, 6, ['iptv-epg-fr', 'xmltvfr'])]
    two = review.shifted_feeds(pairs[:3], {})                       # two feeds only: both are shown, Claude decides
    assert {s['feed'] for s in two} == {'epgshare01-fr', 'xmltvfr'}
    status = {'a': {'ok': True}, 'b': {'ok': False, 'error': 'HTTP 404'}}
    cases = review.collect(reg, [], {}, {}, [], NOW, status=status, feeds=[feed('b')])
    assert cases['failed'] == [{'key': 'f:b', 'feed': 'b', 'error': 'HTTP 404', 'provider': 'b', 'file': '',
                                'url': 'https://x', 'grabbed': False}]
    assert cases['dead'] == [{'key': 'a:iptv-epg-fr:Gone.fr', 'source': 'iptv-epg-fr', 'guide_id': 'Gone.fr',
                              'channel': 'ch_old', 'state': 'closed (Old)'}]


def test_channels_reported_missing_leave_the_review_and_are_published(tmp_path):
    path = tmp_path / 'missing.csv'
    review.add_missing({'feed': 'f', 'guide_id': 'X', 'name': 'Canal X', 'country': 'fr', 'website': '',
                        'date': '2026-12-03'}, path)
    u = [{'key': f'u:f:{g}', 'feed': 'f', 'guide_id': g, 'name': g, 'countries': ['fr'], 'programmes': [],
          'candidates': []} for g in ('X', 'Y')]
    day = review.select({'disagreements': [], 'unmapped': u}, {}, date(2026, 12, 3), review.read_missing(path))
    assert [x['guide_id'] for x in day['unmapped']] == ['Y']
    mapped = {'f': {'mapped': {}, 'unmapped': {'X': 'Canal X'}, 'closed': {}}}
    assert review.published_missing(mapped, 'now', path)['channels'][0]['name'] == 'Canal X'
    mapped['f']['unmapped'] = {}                                         # added to the registry, then mapped
    assert review.published_missing(mapped, 'now', path)['channels'] == []


def test_offset_unalias_and_missing_commands(tmp_path, monkeypatch):
    src = tmp_path / 'sources'
    (src / 'fr').mkdir(parents=True)
    (src / 'be').mkdir()
    (src / 'providers.toml').write_text('[provider.p]\nname = "P"\nkind = "xmltv"\nrank = 1\n', encoding='utf-8')
    (src / 'fr' / 'p.toml').write_text('[[feed]]\nid = "p-fr"\nurl = "https://x/fr.xml"\ncountries = ["fr"]\n',
                                       encoding='utf-8')
    (src / 'be' / 'p.toml').write_text('[[feed]]\nid = "p-be"\nurl = "https://x/be.xml"\ncountries = ["be"]\n',
                                       encoding='utf-8')
    assert cli.main(['--sources', str(src), 'offset', 'p-fr', '1', '--reason', 'France 2 news at 18:00']) == 0
    feeds = {f.id: f for f in cli.sources.load(src)}
    assert (feeds['p-fr'].time_offset, feeds['p-be'].time_offset) == (1.0, 0.0)
    assert cli.main(['--sources', str(src), 'offset', 'p-fr', '0']) == 0
    assert {f.id: f for f in cli.sources.load(src)}['p-fr'].time_offset == 0.0
    aliases = tmp_path / 'aliases.csv'
    aliases.write_text('source,guide_id,channel\na,x,ch_fr2\nb,y,none\n', encoding='utf-8')
    monkeypatch.setattr(mapping, 'ALIASES', aliases)
    assert cli.main(['unalias', 'a', 'x']) == 0 and cli.main(['unalias', 'a', 'x']) == 1
    assert aliases.read_text(encoding='utf-8') == 'source,guide_id,channel\nb,y,none\n'
    monkeypatch.setattr(review, 'MISSING', tmp_path / 'missing.csv')
    assert cli.main(['missing', 'a', 'Z', '--name', 'Canal Z', '--country', 'fr']) == 0
    assert review.read_missing()[0]['name'] == 'Canal Z'


def test_a_missing_timeshift_keeps_its_parent_and_hours(tmp_path):
    path = tmp_path / 'missing.csv'
    review.add_missing({'feed': 'f', 'guide_id': 'X+1', 'name': 'Canal X +1', 'country': 'fr', 'website': '',
                        'date': '2026-12-05', 'parent': 'ch_xxxxxxxxxx', 'timeshift': '1'}, path)
    review.add_missing({'feed': 'f', 'guide_id': 'Y', 'name': 'Canal Y', 'country': 'fr', 'date': '2026-12-05'}, path)
    rows = {r['guide_id']: r for r in review.read_missing(path)}
    assert (rows['X+1']['parent'], rows['X+1']['timeshift']) == ('ch_xxxxxxxxxx', '1')
    assert (rows['Y']['parent'], rows['Y']['timeshift']) == ('', '')
    published = review.published_missing({'f': {'unmapped': {'X+1': 'Canal X +1'}}}, 'now', path)
    assert published['channels'][0]['timeshift'] == '1'


def test_editions_without_a_guide_are_proposed_for_an_inherited_guide():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    reg = mapping.build({'channels': [
        {'id': 'ch_f3', 'name': 'France 3', 'country': 'fr', 'status': 'active'},
        {'id': 'ch_f3az', 'name': "France 3 Cote d'Azur", 'country': 'fr', 'status': 'active', 'parent': 'ch_f3'},
        {'id': 'ch_f3al', 'name': 'France 3 Alsace', 'country': 'fr', 'status': 'active', 'parent': 'ch_f3'},
        {'id': 'ch_f3p1', 'name': 'France 3 +1', 'country': 'fr', 'status': 'active', 'parent': 'ch_f3',
         'timeshift': 1},
        {'id': 'ch_f3li', 'name': 'France 3 Limousin', 'country': 'fr', 'status': 'active', 'parent': 'ch_f3'},
        {'id': 'ch_x', 'name': 'X', 'country': 'zz', 'status': 'active'},
        {'id': 'ch_xw', 'name': 'X West', 'country': 'zz', 'status': 'active', 'parent': 'ch_x'}]})
    show = Programme(start=now + timedelta(hours=1), stop=now + timedelta(hours=2), title='Des chiffres')
    today = {'ch_f3': [show], 'ch_f3al': [show], 'ch_x': [show]}
    cases = review.editions_without_guide(reg, today, {'ch_f3li'}, now)
    assert sorted(c['channel'] for c in cases) == ['ch_f3az', 'ch_xw']     # not the guided, timeshift, inherited ones
    day = review.select({'disagreements': [], 'unmapped': [], 'editions': cases}, {}, now.date())
    assert [e['channel'] for e in day['editions']] == ['ch_f3az']          # target countries only
    assert review.count(day) == 1 and "France 3 Cote d'Azur `ch_f3az` (fr), edition of France 3" in review.summary(day)
    gone = review.select({'disagreements': [], 'unmapped': [], 'editions': cases},
                         {'e:ch_f3az': {'key': 'e:ch_f3az', 'reason': 'own', 'date': '2026-12-04'}}, now.date())
    assert gone['editions'] == []


def test_a_disagreement_or_a_shift_is_a_case_once_the_last_passes_all_saw_it():
    def cases(*keys):
        return {'disagreements': [{'key': k} for k in keys if k.startswith('d:')],
                'shifts': [{'key': k} for k in keys if k.startswith('s:')], 'unmapped': [{'key': 'u:f:x'}]}
    def bare(data):
        return {**data, 'unmapped': []}
    last = cases('d:ch_a:x:y', 'd:ch_b:x:y', 's:f:+1')
    kept = review.persistent(last, [cases('d:ch_a:x:y', 's:f:+1'), cases('d:ch_a:x:y', 'd:ch_b:x:y', 's:f:+1')])
    assert [d['key'] for d in kept['disagreements']] == ['d:ch_a:x:y']      # ch_b: not seen by the pass before
    assert [s['key'] for s in kept['shifts']] == ['s:f:+1']
    assert kept['unmapped'] == last['unmapped']                              # other cases are not held back
    assert kept['waiting'] == {'disagreements': 1, 'shifts': 0}
    alone = review.persistent(last, [])                                      # no pass before: nothing yet
    assert alone['disagreements'] == [] and alone['waiting'] == {'disagreements': 2, 'shifts': 1}
    day = review.select(bare(alone), {}, date(2026, 12, 6))
    assert 'Not shown yet, seen by fewer than the last 3 passes' in review.summary(day)


def test_unproven_none_aliases_are_put_back_as_on_main(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('unproven_none', review.ROOT / '.github/scripts/unproven_none.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    main = tmp_path / 'main.csv'
    main.write_text('source,guide_id,channel\nf,CANAL+.fr,ch_c\nf,Old.fr,none\n', encoding='utf-8')
    aliases = tmp_path / 'aliases.csv'
    aliases.write_text('source,guide_id,channel\nf,CANAL+.fr,none\nf,Filler.fr,none\nf,New.fr,none\n'
                       'f,Old.fr,none\nf,Ok.fr,ch_ok\n', encoding='utf-8')
    proofs = tmp_path / 'proofs.csv'
    review.add_proof({'source': 'f', 'guide_id': 'New.fr', 'channel': 'none', 'proof': 'https://tv.example/new',
                      'date': '2026-12-06'}, proofs)
    assert mod.put_back(aliases, main, proofs) == [('f', 'CANAL+.fr'), ('f', 'Filler.fr')]
    assert aliases.read_text(encoding='utf-8') == ('source,guide_id,channel\nf,CANAL+.fr,ch_c\nf,New.fr,none\n'
                                                   'f,Ok.fr,ch_ok\nf,Old.fr,none\n')
    assert mod.put_back(aliases, main, proofs) == []                          # nothing left to put back
