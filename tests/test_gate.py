import subprocess

from worldwide_tv_epg import gate, proofs

CASES = {
    'd:ch_fr2:a:b': {'key': 'd:ch_fr2:a:b', 'kind': 'd', 'feeds': ['a', 'b'], 'targets': [['a', 'F2'], ['b', 'G2']],
                     'terms': ['France 2']},
    's:sh:+1': {'key': 's:sh:+1', 'kind': 's', 'feeds': ['sh'], 'targets': [], 'terms': ['TF1', 'M6']},
    'u:a:New': {'key': 'u:a:New', 'kind': 'u', 'feeds': ['a'], 'targets': [['a', 'New']], 'terms': ['New TV']},
}
PAGES = {'https://tv.example/f2': b'<html><h1>FRANCE 2 : programme TV</h1></html>',
         'https://tv.example/other': b'<html>Arte ce soir</html>',
         'https://tv.example/tf1': b'<p>Programme de TF1</p>'}


def fetch(url):
    return proofs.Page(200, PAGES[url], url) if url in PAGES else proofs.Page(403, error='HTTP 403')


def repo(tmp_path):
    def git(*a):
        subprocess.run(['git', *a], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / 'mapping').mkdir()
    (tmp_path / 'sources' / 'fr').mkdir(parents=True)
    (tmp_path / 'mapping' / 'aliases.csv').write_text('source,guide_id,channel\na,F2,ch_fr2\nb,G2,ch_fr2\n',
                                                      encoding='utf-8')
    (tmp_path / 'mapping' / 'reviewed.csv').write_text('key,reason,date\n', encoding='utf-8')
    (tmp_path / 'sources' / 'fr' / 'p.toml').write_text('[[feed]]\nid = "sh"\n', encoding='utf-8')
    (tmp_path / 'sources' / 'fr' / 'q.toml').write_text('[[feed]]\nid = "q"\n', encoding='utf-8')
    git('init', '-q')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '.')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'main')
    return tmp_path


def d(case, action, cls='A', **kw):
    return {'case': case, 'action': action, 'class': cls, 'target': None, 'feed': '', 'value': '', 'proof': '',
            'reason': 'r', **kw}


def test_proofs_are_read_and_must_name_the_channel_and_not_be_a_feed_of_the_case():
    assert proofs.check('https://tv.example/f2', ['France 2'], set(), fetch).ok
    assert proofs.check('https://tv.example/other', ['France 2'], set(), fetch).why.startswith('the page does not')
    assert 'not readable' in proofs.check('https://tv.example/x', ['France 2'], set(), fetch).why
    assert 'cannot prove itself' in proofs.check('https://feed.example/f2', ['France 2'], {'feed.example'}, fetch).why
    assert not proofs.check('', ['France 2'], set(), fetch).ok


def test_the_gate_keeps_what_is_proven_and_puts_back_the_rest(tmp_path):
    root = repo(tmp_path)
    (root / 'mapping' / 'aliases.csv').write_text(
        'source,guide_id,channel\na,F2,none\na,New,ch_new\nb,G2,none\nz,Hand,ch_x\n', encoding='utf-8')
    (root / 'mapping' / 'reviewed.csv').write_text('key,reason,date\ns:sh:+1,doubt,2026-12-08\nx:y,r,2026-12-08\n',
                                                   encoding='utf-8')
    (root / 'sources' / 'fr' / 'q.toml').write_text('[[feed]]\nid = "q"\ntime_offset = 1\n', encoding='utf-8')
    decisions = [
        d('d:ch_fr2:a:b', 'alias', 'B', target=['a', 'F2'], value='none', proof='https://tv.example/f2'),   # proven
        d('d:ch_fr2:a:b', 'alias', 'B', target=['b', 'G2'], value='none', proof='https://tv.example/other'),  # not
        d('u:a:New', 'alias', target=['a', 'New'], value='ch_new'),
        d('s:sh:+1', 'dismiss'),
    ]
    out = gate.run(root, CASES, decisions, {'a': 'feed-a.example'}, fetch)
    assert (root / 'mapping' / 'aliases.csv').read_text(encoding='utf-8') == (
        'source,guide_id,channel\na,F2,none\na,New,ch_new\nb,G2,ch_fr2\n')          # G2 and the hand edit put back
    assert (root / 'mapping' / 'reviewed.csv').read_text(encoding='utf-8') == (
        'key,reason,date\ns:sh:+1,doubt,2026-12-08\n')
    assert (root / 'sources' / 'fr' / 'q.toml').read_text(encoding='utf-8') == '[[feed]]\nid = "q"\n'
    assert not out.hold
    assert '**put back**: the page does not name France 2' in out.report
    assert '4 decisions on 3 of 3 cases.' in out.report


def test_an_offset_stands_with_its_proof_and_too_many_removals_hold_everything(tmp_path):
    root = repo(tmp_path)
    (root / 'sources' / 'fr' / 'p.toml').write_text('[[feed]]\nid = "sh"\ntime_offset = 1\n', encoding='utf-8')
    decisions = [d('s:sh:+1', 'offset', 'B', feed='sh', value='1', proof='https://tv.example/tf1')]
    out = gate.run(root, CASES, decisions, {}, fetch, max_b=0)
    assert 'time_offset = 1' in (root / 'sources' / 'fr' / 'p.toml').read_text(encoding='utf-8')
    assert out.hold and 'Not merged' in out.report
    assert 'Cases without a decision' in out.report and '`u:a:New`' in out.report


def test_rows_of_main_stay_when_a_command_rewrites_the_file_with_more_columns(tmp_path):
    def git(*a):
        subprocess.run(['git', *a], cwd=root, check=True, capture_output=True)
    root = repo(tmp_path)
    (root / 'mapping' / 'missing.csv').write_text('feed,guide_id,name,country,website,date\n'
                                                  'x,Old.fr,Old TV,fr,,2026-12-03\n', encoding='utf-8')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '.')
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'missing')
    rewritten = ('feed,guide_id,name,country,website,date,parent,timeshift\n'
                 'x,Old.fr,Old TV,fr,,2026-12-03,,\na,New,New TV,fr,,2026-12-08,,\nz,Hand,Hand TV,fr,,2026-12-08,,\n')
    (root / 'mapping' / 'missing.csv').write_text(rewritten, encoding='utf-8')
    out = gate.run(root, CASES, [d('u:a:New', 'missing', target=['a', 'New'], value='New TV')], {}, fetch)
    text = (root / 'mapping' / 'missing.csv').read_text(encoding='utf-8')
    assert 'x,Old.fr,Old TV' in text and 'a,New,New TV' in text and 'Hand' not in text
    assert out.put_back == ['mapping/missing.csv: 1 row(s) without a decision removed, 0 row(s) of main put back']
