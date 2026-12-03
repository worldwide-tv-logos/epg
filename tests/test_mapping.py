from worldwide_tv_epg.model import Guide
from worldwide_tv_epg.pipeline import mapping
from worldwide_tv_epg.sources import Feed


def test_an_alias_wins_and_follows_a_merged_channel(reg):
    assert reg.how('iptv-epg-fr', 'Deux.fr', ['Something else'], ('fr',)) == ('ch_fr2', mapping.ALIAS)
    assert reg.resolve('iptv-epg-fr', 'Ren.fr', [], ('fr',)) == 'ch_fr2'
    assert reg.resolve('xmltvfr', 'Deux.fr', [], ('fr',)) is None            # an alias belongs to its source
    assert reg.resolve('iptv-epg-fr', 'Gone.fr', ['Gone'], ('fr',)) is None
    assert reg.dead_aliases == [('iptv-epg-fr', 'Gone.fr', 'ch_old')]


def test_every_iptv_org_id_of_a_channel(reg):
    assert reg.how('iptv-epg-fr', 'tf1.fr', [], ('fr',)) == ('ch_tf1', mapping.IPTV)    # case aside
    assert reg.resolve('iptv-epg-fr', 'France3.fr@Alsace', [], ('fr',)) == 'ch_f3a'
    assert reg.resolve('iptv-epg-fr', 'France3Alsace.fr', [], ('fr',)) == 'ch_f3a'   # a former ID
    assert reg.resolve('iptv-epg-uk', 'BBCOne.uk', [], ('uk',)) == 'ch_bb1'          # only `iptv` given


def test_main_feed_of_a_grabber_is_the_channel_itself(reg):
    assert reg.resolve('blue-ch', 'BBCOne.uk@SD', [], ('ch',)) == 'ch_bb1'
    assert reg.resolve('blue-ch', 'BBCOne.uk@HD', [], ('ch',)) == 'ch_bb1'
    assert reg.resolve('blue-ch', 'BBCOne.uk@Scotland', [], ('ch',)) is None     # another feed, never stripped


def test_names_in_the_source_countries(reg):
    assert reg.how('xmltvfr', 'x1', ['France 2 HD'], ('fr', 'be')) == ('ch_fr2', mapping.NAME)
    assert reg.resolve('iptv-epg-uk', 'x', ['UK - BBC Two'], ('uk',)) == 'ch_bb2'   # country prefix dropped
    assert reg.resolve('xmltvfr', 'x2', ['TF 1'], ('fr',)) == 'ch_tf1'              # another name
    assert reg.resolve('xmltvfr', 'x3', ['La Une'], ('fr',)) is None                # not in the source's countries
    assert reg.resolve('xmltvfr', 'x4', ['M6'], ('fr',)) is None                    # two channels: nothing guessed
    assert reg.resolve('iptv-epg-fr', 'Old.fr', ['Old'], ('fr',)) is None           # closed


def test_quality_marks_and_a_final_tv(reg):
    channels = {'channels': [
        {'id': 'ch_w', 'name': 'Cinemax West', 'country': 'us', 'status': 'active'},
        {'id': 'ch_whd', 'name': 'Cinemax West HD', 'country': 'us', 'status': 'active'},
        {'id': 'ch_bl', 'name': 'Bloomberg TV', 'country': 'us', 'status': 'active'},
        {'id': 'ch_tsn', 'name': 'TSN2', 'country': 'ca', 'status': 'active'},
        {'id': 'ch_one', 'name': 'One TV', 'country': 'eg', 'status': 'active'},
        {'id': 'ch_hi', 'name': 'History', 'country': 'be', 'status': 'active'},
    ]}
    r = mapping.build(channels)
    assert r.resolve('s', 'a', ['US - Cinemax West'], ('us',)) == 'ch_w'        # two channels told apart by "HD"
    assert r.resolve('s', 'b', ['Cinemax West HD'], ('us',)) == 'ch_whd'
    assert r.resolve('s', 'c', ['BLOOMBERG'], ('us',)) == 'ch_bl'               # a final "TV" dropped
    assert r.resolve('s', 'd', ['TSN 2 HD'], ('ca',)) == 'ch_tsn'               # a number joined to its word
    assert r.resolve('s', 'e', ['On E HD'], ('eg',)) is None                    # "On E" is not "One"
    assert r.resolve('s', 'f', ['History.TV'], ('be',)) == 'ch_hi'


def test_a_timeshift_is_never_its_channel(reg):
    assert reg.resolve('iptv-epg-fr', 'TF1+1.fr', ['FR - TF1 + 1'], ('fr',)) is None
    r = mapping.build({'channels': [{'id': 'ch_tf1', 'name': 'TF1', 'country': 'fr', 'status': 'active'},
                                    {'id': 'ch_tf11', 'name': 'TF1 +1', 'country': 'fr', 'status': 'active'}]})
    assert r.resolve('iptv-epg-fr', 'TF1+1.fr', ['FR - TF1 +1'], ('fr',)) == 'ch_tf11'


def test_the_published_mapping_of_a_feed(reg):
    feed = Feed('xmltvfr', 'https://x', ('fr',), 'fr', 'xmltvfr', 'xmltvfr', 'xmltv', 1, 'main', 0.0)
    guide = Guide(names={'a': ['France 2'], 'b': ['Nobody']}, programmes={'a': [], 'b': []})
    assert mapping.feed_mapping(reg, feed, guide) == {'mapped': {'a': ['ch_fr2', 'name']}, 'unmapped': {'b': 'Nobody'},
                                                      'closed': {}}


def test_a_guide_channel_of_a_closed_channel_is_reported(reg):
    feed = Feed('iptv-epg-fr', 'https://x', ('fr',), 'fr', 'iptv-epg', 'iptv-epg', 'xmltv', 1, 'main', 0.0)
    guide = Guide(names={'Gone.fr': ['Gone'], 'o': ['OLD'], 'x': ['Old +1']},
                  programmes={'Gone.fr': [], 'o': [], 'x': []})
    m = mapping.feed_mapping(reg, feed, guide)
    assert m['closed'] == {'Gone.fr': 'ch_old', 'o': 'ch_old'}       # by its dead alias, by its main name
    assert set(m['unmapped']) == {'Gone.fr', 'o', 'x'}


def test_the_aliases_of_the_repository_are_read():
    aliases = mapping.read_aliases()
    assert len(aliases) > 900 and all(c.startswith("ch_") or c == mapping.NONE for _, _, c in aliases)
    assert len({(s, g) for s, g, _ in aliases}) == len(aliases)                 # one channel per guide ID


def test_an_alias_to_none_maps_to_nothing():
    r = mapping.build({'channels': [{'id': 'ch_a', 'name': 'arte', 'country': 'de', 'status': 'active',
                                     'iptv_ids': ['Arte.de']}]}, [('xmltvfr', 'Arte.de', 'none')])
    assert r.resolve('xmltvfr', 'Arte.de', ['arte'], ('de',)) is None and r.dead_aliases == []
    assert r.resolve('iptv-epg-de', 'Arte.de', [], ('de',)) == 'ch_a'
