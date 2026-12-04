import gzip
import lzma
from datetime import UTC, datetime

from worldwide_tv_epg.model import Programme
from worldwide_tv_epg.sources import xmltv

SAMPLE = b'''<?xml version="1.0" encoding="UTF-8"?>
<tv>
  <channel id="TF1.fr"><display-name>TF1</display-name><display-name>TF1 HD</display-name></channel>
  <programme start="20261124200000 +0100" stop="20261124210000 +0100" channel="TF1.fr">
    <title lang="en">News</title><title lang="fr">Le journal</title>
    <desc lang="fr">Informations.</desc><category lang="fr">Info</category><category lang="fr">Info</category>
    <episode-num system="onscreen">S01E02</episode-num><icon src="https://x/i.jpg"/>
  </programme>
  <programme start="2026112421" channel="TF1.fr"><title>Film</title></programme>
  <programme start="bad" channel="TF1.fr"><title>Ignored</title></programme>
</tv>'''


def test_parse_prefers_the_language_and_reads_utc_times():
    g = xmltv.parse(SAMPLE, 'fr')
    assert g.names == {'TF1.fr': ['TF1', 'TF1 HD']}
    first, second = g.programmes['TF1.fr']
    assert first.title == 'Le journal' and first.desc == 'Informations.'
    assert first.start == datetime(2026, 11, 24, 19, 0, tzinfo=UTC)
    assert first.categories == ('Info',) and first.episode == 'S01E02' and first.icon == 'https://x/i.jpg'
    assert second.start == datetime(2026, 11, 24, 21, 0, tzinfo=UTC) and second.stop is None


def test_compressed_files():
    assert xmltv.parse(gzip.compress(SAMPLE)).names == xmltv.parse(lzma.compress(SAMPLE)).names


def test_programme_round_trip():
    p = xmltv.parse(SAMPLE, 'fr').programmes['TF1.fr'][0]
    assert Programme.from_dict(p.to_dict()) == p
    assert p.to_dict()['start'] == '2026-11-24T19:00:00Z'


FULL = '''<?xml version="1.0" encoding="UTF-8"?>
<tv>
  <programme start="20261124200000 +0000" stop="20261124220000 +0000" channel="X">
    <title lang="fr">Le film</title><sub-title lang="fr">Partie 1</sub-title><desc lang="fr">Un thriller.</desc>
    <credits><director>Pete Segal</director><actor role="Max">Dave Bautista</actor><actor>Ann Smith</actor>
      <guest>Cécile Bois (Laure Grenadier)</guest><unknown>Nobody</unknown></credits>
    <date>2024</date><category lang="fr">Film</category><category lang="nl">Film NL</category>
    <keyword>direct</keyword><icon src="https://x/a.jpg"/><icon src="https://x/b.jpg"/><country>Etats-Unis</country>
    <episode-num system="xmltv_ns">1.4.</episode-num><video><quality>HD</quality></video>
    <previously-shown/><new/><live/>
    <rating system="CSA"><value>-10</value></rating><star-rating system="IMDb"><value>7.2</value></star-rating>
    <review type="text">Bien mené.</review><image>https://x/a.jpg</image><image>https://x/c.jpg</image>
  </programme>
  <programme start="20261124220000 +0000" channel="X"><title>Serie</title><episode-num>S1 E3</episode-num></programme>
</tv>'''.encode()


def test_every_field_a_source_gives_is_kept():
    p, q = xmltv.parse(FULL, 'fr').programmes['X']
    assert (p.subtitle, p.desc, p.date, p.review, p.quality) == ('Partie 1', 'Un thriller.', '2024', 'Bien mené.', 'HD')
    assert p.credits == (('director', ('Pete Segal',)), ('actor', ('Dave Bautista (Max)', 'Ann Smith')),
                         ('guest', ('Cécile Bois (Laure Grenadier)',)))
    assert p.categories == ('Film',) and p.keywords == ('direct',) and p.countries == ('Etats-Unis',)
    assert p.icon == 'https://x/a.jpg' and p.images == ('https://x/b.jpg', 'https://x/c.jpg')
    assert (p.episode_ns, p.episode) == ('1.4.', 'S2 E5')
    assert p.ratings == (('CSA', '-10'),) and p.star_ratings == (('IMDb', '7.2'),)
    assert p.flags == ('new', 'live', 'previously_shown')
    assert q.episode == 'S1 E3' and q.episode_ns == ''          # iptv-epg: an episode-num without a system


def test_every_field_survives_the_published_files():
    """JSON (archives, applications) and XMLTV (players) give back the same programme."""
    from worldwide_tv_epg.publish.xmltv import xmltv as write
    p, q = xmltv.parse(FULL, 'fr').programmes['X']
    assert Programme.from_dict(p.to_dict()) == p and Programme.from_dict(q.to_dict()) == q
    d = p.to_dict()
    assert d['credits']['actor'] == ['Dave Bautista (Max)', 'Ann Smith'] and d['new'] is True
    assert d['ratings'] == [{'system': 'CSA', 'value': '-10'}] and 'keywords' in d and 'stop' in d
    back = xmltv.parse(write([{'id': 'X', 'name': 'X'}], {'X': [p, q]}), 'fr').programmes['X']
    assert back == [p, q]


def test_onscreen_numbering_from_xmltv_ns():
    assert xmltv.onscreen('1.4.') == 'S2 E5' and xmltv.onscreen('.4.') == 'E5'
    assert xmltv.onscreen('0.9/10.0/1') == 'S1 E10' and xmltv.onscreen('..') == ''
