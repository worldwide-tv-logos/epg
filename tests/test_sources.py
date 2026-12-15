import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from worldwide_tv_epg import sources
from worldwide_tv_epg.cli import ROOT
from worldwide_tv_epg.model import Guide, Programme
from worldwide_tv_epg.sources import fixes

FIXTURES = Path(__file__).parent / 'fixtures'
COMMIT = 'c91ce94fa60a8e524fdf21f0f41295782695716f'


def provider(key: str, rank: int = 1, role: str = 'main', kind: str = 'xmltv', extra: str = '') -> str:
    return (f'[provider.{key}]\nname = "{key.title()}"\nkind = "{kind}"\nrank = {rank}\nrole = "{role}"\n'
            f'language = "fr"\n{extra}\n')


def feed(fid: str, countries: str = '"fr"', extra: str = '') -> str:
    return f'[[feed]]\nid = "{fid}"\nurl = "https://example.org/{fid}.xml.gz"\ncountries = [{countries}]\n{extra}\n'


def tree(root: Path, providers: str, files: dict[str, str], grabber: bool = False) -> Path:
    """sources/ in `root`: providers.toml and the feed files `{'fr/name.toml': content}`."""
    src = root / 'sources'
    src.mkdir()
    head = (f'[grabber]\nrepository = "iptv-org/epg"\ncommit = "{COMMIT}"\ndays = 3\nmax_connections = 2\n'
            'timeout = 30\n\n') if grabber else ''
    (src / 'providers.toml').write_text(head + providers, encoding='utf-8')
    for rel, content in files.items():
        (src / rel).parent.mkdir(exist_ok=True)
        (src / rel).write_text(content, encoding='utf-8')
    return src


def test_every_provider_file_is_valid_and_has_a_reader():
    feeds = sources.load(ROOT / 'sources')
    assert feeds[0].id == 'iptv-epg-at' and feeds[-1].provider == 'telecablesat'
    assert [f.rank for f in feeds] == sorted(f.rank for f in feeds)
    assert set(sources.READERS) == set(sources.KINDS)
    assert all(f.kind in sources.READERS and f.language for f in feeds)
    assert all(f.file == f'sources/{f.countries[0]}/{f.provider}.toml' for f in feeds)
    assert sources.grabber(ROOT / 'sources').repository == 'iptv-org/epg'


def test_feeds_ordered_by_rank_provider_country_then_file_and_defaults_of_the_provider(tmp_path):
    src = tree(tmp_path, provider('b-second', rank=2) + provider('a-first', rank=3, role='fallback')
               + provider('c-first', rank=1), {
                   'fr/b-second.toml': feed('b-fr'),
                   'be/b-second.toml': feed('b-be', '"be"', 'language = "nl"') + feed('b-be2', '"be"'),
                   'fr/a-first.toml': feed('a-fr'),
                   'fr/c-first.toml': feed('c-fr')})
    feeds = sources.load(src)
    assert [f.id for f in feeds] == ['c-fr', 'b-be', 'b-be2', 'b-fr', 'a-fr']
    assert feeds[1].language == 'nl' and feeds[3].language == 'fr' and feeds[1].file == 'sources/be/b-second.toml'
    assert feeds[4].role == 'fallback' and feeds[4].provider == 'a-first' and feeds[4].time_offset == 0


@pytest.mark.parametrize('providers, files, error', [
    (provider('x', kind='json'), {'fr/x.toml': feed('x')}, 'kind'),
    (provider('x', rank=0), {'fr/x.toml': feed('x')}, 'rank'),
    (provider('x', role='backup'), {'fr/x.toml': feed('x')}, 'role'),
    (provider('x', extra='time_offset = 30'), {'fr/x.toml': feed('x')}, 'time_offset'),
    (provider('x', extra='priority = 2'), {'fr/x.toml': feed('x')}, 'unknown provider setting'),
    (provider('x'), {'fr/x.toml': feed('x').replace('https', 'http')}, 'https'),
    (provider('x'), {'fr/x.toml': feed('x', '"FR"')}, 'two-letter'),
    (provider('x'), {'fr/x.toml': feed('x', extra='priority = 2')}, 'unknown setting'),
    (provider('x'), {'fr/x.toml': '# nothing\n'}, 'no feed'),
    (provider('x'), {'be/x.toml': feed('x')}, 'first country must be be'),
    (provider('x'), {'fr/x.toml': feed('x'), 'fr/y.toml': feed('y')}, 'no provider y'),
    (provider('x') + provider('y'), {'fr/x.toml': feed('x')}, 'provider without a feed'),
    (provider('x'), {'france/x.toml': feed('x')}, 'two-letter country code'),
    (provider('x'), {'fr/x.toml': feed('x'), 'fr/notes.txt': ''}, 'files of no feed'),
    ('', {'fr/x.toml': feed('x')}, 'no provider'),
])
def test_invalid_source_files_are_refused(tmp_path, providers, files, error):
    src = tree(tmp_path, providers, files)
    with pytest.raises(sources.SourceError, match=error):
        sources.load(src)


GRABBED = '[[feed]]\nid = "site-fr"\ncountries = ["fr"]\n'


def test_a_grabbed_feed_reads_the_channel_list_next_to_it(tmp_path):
    src = tree(tmp_path, provider('site', kind='iptv-org'),
               {'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': '<channels/>'}, grabber=True)
    feed, = sources.load(src)
    assert feed.grabbed and feed.url == '' and feed.channels == 'sources/fr/site-fr.channels.xml'
    assert sources.grabber(src).commit == COMMIT


def test_grab_settings_come_from_the_grabber_and_a_provider_can_set_its_own(tmp_path):
    slow = provider('slow', kind='iptv-org', extra='max_connections = 1\ntimeout = 90\ndelay = 8')
    src = tree(tmp_path, provider('site', kind='iptv-org') + slow,
               {'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': '<channels/>',
                'fr/slow.toml': GRABBED.replace('site-fr', 'slow-fr'), 'fr/slow-fr.channels.xml': '<channels/>'},
               grabber=True)
    feeds = {f.id: dict(f.grab) for f in sources.load(src)}
    assert feeds['site-fr'] == {'days': 3, 'max_connections': 2, 'timeout': 30}
    assert feeds['slow-fr'] == {'days': 3, 'max_connections': 1, 'timeout': 90, 'delay': 8}


@pytest.mark.parametrize('providers, error', [
    (provider('site', kind='iptv-org', extra='max_connections = 0'), 'max_connections must be a whole number'),
    (provider('site', kind='iptv-org', extra='days = 30'), 'days must be a whole number'),
    (provider('site', kind='iptv-org', extra='delay = 120'), 'delay must be a whole number'),
    (provider('site', kind='xmltv', extra='timeout = 60'), 'only for a provider of kind iptv-org'),
])
def test_invalid_grab_settings_are_refused(tmp_path, providers, error):
    src = tree(tmp_path, providers, {'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': ''}, grabber=True)
    with pytest.raises(sources.SourceError, match=error):
        sources.load(src)


@pytest.mark.parametrize('files, grabber, error', [
    ({'fr/site.toml': GRABBED}, True, 'site-fr.channels.xml not found'),
    ({'fr/site.toml': GRABBED + 'url = "https://x"\n', 'fr/site-fr.channels.xml': ''}, True, 'no `url`'),
    ({'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': ''}, False, r'\[grabber\]'),
    ({'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': '', 'fr/old.channels.xml': ''}, True, 'files of no feed'),
])
def test_invalid_grabbed_feeds_are_refused(tmp_path, files, grabber, error):
    src = tree(tmp_path, provider('site', kind='iptv-org'), files, grabber=grabber)
    with pytest.raises(sources.SourceError, match=error):
        sources.load(src)


def test_a_feed_that_gives_too_little_is_reported(tmp_path):
    from worldwide_tv_epg.cli import shortfall
    listed = '<channels>' + '<channel site="x" xmltv_id="A.fr">A</channel>' * 10 + '</channels>'
    src = tree(tmp_path, provider('site', kind='iptv-org') + provider('file'),
               {'fr/site.toml': GRABBED, 'fr/site-fr.channels.xml': listed, 'fr/file.toml': feed('file-fr')},
               grabber=True)
    grabbed, downloaded = sorted(sources.load(src), key=lambda f: f.grabbed, reverse=True)
    assert shortfall(grabbed, 4, tmp_path) == '4 of the 10 channels of its list grabbed'
    assert shortfall(grabbed, 5, tmp_path) == ''
    assert shortfall(downloaded, 0, tmp_path) == 'no channel read' == shortfall(grabbed, 0, tmp_path)
    assert shortfall(downloaded, 3, tmp_path) == ''
    events = dataclasses.replace(grabbed, min_channels=2)          # a list of event channels: its own minimum
    assert shortfall(events, 2, tmp_path) == ''
    assert shortfall(events, 1, tmp_path) == '1 channels read, fewer than its min_channels (2)'


def test_min_channels_is_read_and_checked(tmp_path):
    src = tree(tmp_path, provider('x'), {'fr/x.toml': feed('x', extra='min_channels = 3')})
    assert sources.load(src)[0].min_channels == 3
    (tmp_path / 'bad').mkdir()
    src = tree(tmp_path / 'bad', provider('x'), {'fr/x.toml': feed('x', extra='min_channels = -1')})
    with pytest.raises(sources.SourceError, match='min_channels'):
        sources.load(src)


def test_a_feed_id_is_unique_across_providers(tmp_path):
    src = tree(tmp_path, provider('one') + provider('two'), {'fr/one.toml': feed('same'), 'fr/two.toml': feed('same')})
    with pytest.raises(sources.SourceError, match='duplicate'):
        sources.load(src)


@pytest.mark.parametrize('fid', ['iptv-epg-fr', 'xmltvfr'])
def test_real_extract_of_each_provider_is_read(fid):
    feed = next(f for f in sources.load(ROOT / 'sources') if f.id == fid)
    guide = sources.read(feed, (FIXTURES / f'{fid}.xml').read_bytes())
    assert set(guide.programmes) == {'TF1.fr', 'France2.fr'}
    assert all(len(progs) == 3 for progs in guide.programmes.values())
    p = guide.programmes['TF1.fr'][0]
    assert p.start.tzinfo == UTC and p.stop > p.start and p.title


def test_declared_time_offset_shifts_every_programme():
    start = datetime(2026, 11, 25, 20, 0, tzinfo=UTC)
    guide = Guide(names={'a': ['A']}, programmes={'a': [Programme(start, start + timedelta(hours=1), 'News'),
                                                        Programme(start, None, 'Open')]})
    shifted = fixes.shift(guide, -8)
    assert shifted.programmes['a'][0].start == start - timedelta(hours=8)
    assert shifted.programmes['a'][0].stop == start - timedelta(hours=7) and shifted.programmes['a'][1].stop is None
    assert fixes.shift(guide, 0) is guide
