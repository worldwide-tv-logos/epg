from conftest import CHANNELS

from worldwide_tv_epg import cli, ledger, review
from worldwide_tv_epg.pipeline import mapping

DAY = {
    'failed': [{'key': 'f:bad', 'feed': 'bad'}],
    'shifts': [{'key': 's:sh:+1', 'feed': 'sh', 'hours': 1, 'channels': ['France 2']}],
    'disagreements': [{'key': 'd:ch_fr2:a:b', 'channel': 'ch_fr2', 'name': 'France 2', 'chosen': 'a', 'other': 'b',
                       'chosen_ids': ['F2 (alias)'], 'other_ids': ['France2.fr (iptv-org)']}],
    'dead': [{'key': 'a:a:Gone', 'source': 'a', 'guide_id': 'Gone', 'channel': 'ch_old'}],
    'unmapped': [{'key': 'u:a:New', 'feed': 'a', 'guide_id': 'New', 'name': 'TF 1'}],
    'editions': [{'key': 'e:ch_la1', 'channel': 'ch_la1', 'name': 'La Une'}],
}


def setup(tmp_path, monkeypatch, gate=True, aliases='source,guide_id,channel\na,F2,ch_fr2\na,Gone,ch_old\nsh,X,none\n'):
    path = tmp_path / 'aliases.csv'
    path.write_text(aliases, encoding='utf-8')
    monkeypatch.setattr(mapping, 'ALIASES', path)
    monkeypatch.setattr(review, 'REVIEWED', tmp_path / 'reviewed.csv')
    monkeypatch.setattr(review, 'PROOFS', tmp_path / 'proofs.csv')
    monkeypatch.setattr(review, 'MISSING', tmp_path / 'missing.csv')
    monkeypatch.setattr(ledger, 'GATE', tmp_path / 'gate')
    monkeypatch.setattr(ledger, 'CASES', tmp_path / 'cases.json')
    monkeypatch.setattr(ledger, 'LEDGER', tmp_path / 'decisions.jsonl')
    monkeypatch.setattr(cli, '_registry', lambda args: CHANNELS)
    monkeypatch.chdir(tmp_path)
    ledger.write_cases(ledger.catalogue(DAY))
    if gate:
        (tmp_path / 'gate').mkdir()
        (tmp_path / 'gate' / 'kind').write_text('review-guides', encoding='utf-8')
    return path


def test_the_catalogue_says_which_guide_channels_each_case_concerns():
    cases = {c['key']: c for c in ledger.catalogue(DAY)}
    assert list(cases) == ['f:bad', 's:sh:+1', 'd:ch_fr2:a:b', 'a:a:Gone', 'u:a:New', 'e:ch_la1']
    assert cases['d:ch_fr2:a:b']['targets'] == [['a', 'F2'], ['b', 'France2.fr']]
    assert cases['d:ch_fr2:a:b']['terms'] == ['France 2']
    assert cases['u:a:New']['targets'] == [['a', 'New']]


def test_with_a_gate_open_every_decision_names_its_case_and_its_reason(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    assert cli.main(['alias', 'a', 'New', 'ch_tf1']) == 1                               # no case
    assert cli.main(['alias', 'a', 'New', 'ch_tf1', '--case', 'u:a:New']) == 1          # no reason
    assert cli.main(['alias', 'a', 'New', 'ch_tf1', '--case', 'u:x:Other', '--reason', 'r']) == 1   # not of the day
    assert cli.main(['alias', 'a', 'F2', 'ch_tf1', '--case', 'u:a:New', '--reason', 'r']) == 1      # not its channel
    assert cli.main(['offset', 'sh', '1', '--case', 'u:a:New', '--reason', 'r', '--proof', 'https://p']) == 1  # kind
    assert cli.main(['alias', 'a', 'New', 'ch_tf1', '--case', 'u:a:New', '--reason', 'same name']) == 0
    assert ledger.pending(ledger.read_cases(), ledger.read()) == ['f:bad', 's:sh:+1', 'd:ch_fr2:a:b', 'a:a:Gone',
                                                                  'e:ch_la1']
    d = ledger.read()[0]
    assert (d['case'], d['action'], d['target'], d['value'], d['before'], d['class']) == (
        'u:a:New', 'alias', ['a', 'New'], 'ch_tf1', None, 'A')


def test_what_takes_something_away_needs_a_proof_page(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    case = ['--case', 'd:ch_fr2:a:b', '--reason', 'r']
    assert cli.main(['alias', 'a', 'F2', 'ch_tf1', *case]) == 1                 # a live alias replaced: B
    assert cli.main(['alias', 'a', 'F2', 'ch_tf1', *case, '--proof', 'https://tv.example/f2']) == 0
    assert cli.main(['unalias', 'b', 'France2.fr', *case]) == 1                 # no alias there
    assert cli.main(['offset', 'sh', '1', '--case', 's:sh:+1', '--reason', 'r']) == 1      # an offset is B
    assert cli.main(['unalias', 'sh', 'X', '--case', 's:sh:+1', '--reason', 'none was for the shift']) == 0  # A
    assert cli.main(['unalias', 'a', 'Gone', '--case', 'a:a:Gone', '--reason', 'closed']) == 0             # dead: A
    assert [(d['action'], d['class']) for d in ledger.read()] == [('alias', 'B'), ('unalias', 'A'), ('unalias', 'A')]


def test_settle_dismiss_and_pending(tmp_path, monkeypatch, capsys):
    setup(tmp_path, monkeypatch)
    assert cli.main(['settle', 'f:bad', 'inherited', '--reason', 'r']) == 1      # a feed is fixed, not inherited
    assert cli.main(['settle', 'f:bad', 'fixed', '--reason', 'moved', '--proof', 'https://p/new']) == 0
    assert cli.main(['dismiss', 'e:ch_la1', '--reason', 'doubt: no schedule found', '--tried', 'https://p']) == 0
    assert cli.main(['dismiss', 'u:x:Y', '--reason', 'r']) == 1                  # not a case of the day
    capsys.readouterr()
    assert cli.main(['pending']) == 1
    assert capsys.readouterr().out.split() == ['s:sh:+1', 'd:ch_fr2:a:b', 'a:a:Gone', 'u:a:New']


def test_without_a_gate_the_commands_work_as_before(tmp_path, monkeypatch):
    path = setup(tmp_path, monkeypatch, gate=False)
    assert cli.main(['alias', 'a', 'New', 'ch_tf1']) == 0
    assert cli.main(['unalias', 'a', 'F2']) == 0
    assert 'a,New,ch_tf1' in path.read_text(encoding='utf-8')
    assert ledger.read() == []


def test_a_case_is_never_dismissed_unchecked(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    assert cli.main(['dismiss', 'u:a:New', '--reason', 'doubt: no web check done in this pass']) == 1
    assert cli.main(['dismiss', 'u:a:New', '--reason', 'doubt: nothing found', '--tried', 'https://tv.x']) == 0
    assert cli.main(['dismiss', 'e:ch_la1', '--reason', 'doubt: no schedule online']) == 1     # which pages?
    assert cli.main(['dismiss', 'e:ch_la1', '--reason', 'doubt: x', '--tried', 'the website']) == 1
    assert cli.main(['dismiss', 'e:ch_la1', '--reason', 'its own schedule (rtbf.be)']) == 0    # not a doubt
    assert ledger.read()[0]['proof'] == 'https://tv.x'
