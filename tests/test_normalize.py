from collections import Counter
from datetime import UTC, datetime, timedelta

from worldwide_tv_epg.model import Guide, Programme
from worldwide_tv_epg.pipeline import merge, normalize
from worldwide_tv_epg.sources import Feed

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
RULES = normalize.Rules(no_guide=frozenset({'nodata', 'noeventtoday'}), off_air=frozenset({'sendepause'}))


def prog(start: int, stop: int | None, title: str = 'Film') -> Programme:
    return Programme(start=NOW + timedelta(minutes=start),
                     stop=NOW + timedelta(minutes=stop) if stop is not None else None, title=title)


def test_the_rules_of_the_repository_are_read():
    rules = normalize.load()
    assert rules.is_no_guide('*** No Data ***') and rules.is_no_guide('no event today')
    assert rules.is_no_guide('Aucune diffusion n’est prévue pour le moment')
    assert rules.is_off_air('SENDEPAUSE') and rules.is_off_air('Sem Emissao')
    assert not rules.is_no_guide('Deal or No Deal') and not rules.is_off_air('Paid Programming')


def test_titles_without_a_guide_are_removed_off_air_ones_kept():
    counts = Counter()
    out = normalize.programmes([prog(0, 60, 'No Data'), prog(60, 120, 'Sendepause'), prog(120, 180)], RULES, counts)
    assert [p.title for p in out] == ['Sendepause', 'Film'] and counts == {'no_guide': 1}


def test_a_programme_given_twice_keeps_its_duration():
    """iptv-epg-us, epgshare01-es: the same programme first with no duration, then with its stop."""
    counts = Counter()
    out = normalize.programmes([prog(0, 0, 'News'), prog(0, 60, 'News'), prog(60, 90), prog(60, 90)], RULES, counts)
    assert [(p.title, p.stop - p.start) for p in out] == [('News', timedelta(hours=1)), ('Film', timedelta(minutes=30))]
    assert counts == {'no_duration': 1, 'duplicate': 1}


def test_an_overlap_ends_at_the_next_start_and_the_order_is_restored():
    counts = Counter()
    out = normalize.programmes([prog(50, 100, 'B'), prog(0, 60, 'A'), prog(100, None, 'C'), prog(0, -10, '')],
                               RULES, counts)
    assert [(p.title, p.stop) for p in out] == [('A', NOW + timedelta(minutes=50)),
                                                ('B', NOW + timedelta(minutes=100)), ('C', None)]
    assert counts == {'overlap': 1, 'no_title': 1}


def test_a_channel_left_empty_is_dropped():
    g = Guide(names={'a': ['A'], 'b': ['B']}, programmes={'a': [prog(0, 60, 'No Event Today')], 'b': [prog(0, 60)]})
    out, counts = normalize.guide(g, RULES)
    assert list(out.programmes) == ['b'] and counts == {'no_guide': 1, 'channel_emptied': 1}


def test_off_air_hours_do_not_count_when_a_feed_is_chosen(reg):
    """A feed off air all day does not win over a feed with fewer, real programmes."""
    off = Guide(names={'x': ['TF1']}, programmes={'x': [prog(0, 600, 'Sendepause')]})
    real = Guide(names={'y': ['TF1']}, programmes={'y': [prog(0, 120)]})
    feeds = [(Feed(f, 'https://x', ('fr',), 'fr', f, f, 'xmltv', 1, 'main', 0.0), g)
             for f, g in (('off', off), ('real', real))]
    assert merge.merge(feeds, reg, NOW).chosen == {'ch_tf1': 'off'}
    assert merge.merge(feeds, reg, NOW, rules=RULES).chosen == {'ch_tf1': 'real'}


def test_descriptions_that_say_nothing_are_removed_the_programme_kept():
    rules = normalize.load()
    counts = Counter()
    progs = [Programme(start=NOW + timedelta(minutes=i), stop=None, title='Film', desc=d) for i, d in
             enumerate(['https://iptv-epg.org/help', 'Aucune description.', '\u202b\u202c.', 'Un vrai résumé.'])]
    out = normalize.programmes(progs, rules, counts)
    assert [p.desc for p in out] == ['', '', '', 'Un vrai résumé.'] and counts == {'no_desc': 3}


def test_archived_programmes_lose_their_empty_descriptions():
    """Archives published before a no_desc entry: cleaned when they are read back."""
    progs = {'ch_x': [Programme(start=NOW, stop=None, title='Film', desc='https://iptv-epg.org/help'),
                      Programme(start=NOW, stop=None, title='Film', desc='Un vrai résumé.')]}
    out = normalize.descriptions(progs, normalize.load())
    assert [p.desc for p in out['ch_x']] == ['', 'Un vrai résumé.']


def test_a_programme_named_after_its_channel_is_a_placeholder():
    """sky.com: "BYOBLU" from 00:00 to 06:00, description "BYOBLU"; a described one-show channel keeps its guide."""
    counts = Counter()
    progs = [Programme(start=NOW, stop=NOW + timedelta(hours=6), title='BYOBLU', desc='BYOBLU'),
             Programme(start=NOW + timedelta(hours=6), stop=None, title='Byoblu 24', desc='Notizie.')]
    out = normalize.programmes(progs, RULES, counts, normalize.channel_keys('ByoBlu.it@SD', ['BYOBLU']))
    assert [p.title for p in out] == ['Byoblu 24'] and counts == {'name_only': 1}
    show = [Programme(start=NOW, stop=None, title='Bauer sucht Frau', desc='Inka besucht die Bauern.')]
    assert normalize.programmes(show, RULES, Counter(), normalize.channel_keys('1', ['Bauer sucht Frau'])) == show
