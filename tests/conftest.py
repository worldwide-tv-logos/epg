import pytest

from worldwide_tv_epg.pipeline import mapping

CHANNELS = {'channels': [
    {'id': 'ch_tf1', 'name': 'TF1', 'country': 'fr', 'status': 'active', 'aliases': ['TF 1'], 'logo': 'https://x/tf1.png',
     'iptv': 'TF1.fr', 'iptv_ids': ['TF1.fr']},
    {'id': 'ch_fr2', 'name': 'France 2', 'country': 'fr', 'status': 'active', 'aliases': []},
    {'id': 'ch_la1', 'name': 'La Une', 'country': 'be', 'status': 'active', 'aliases': []},
    {'id': 'ch_bb1', 'name': 'BBC One', 'country': 'uk', 'status': 'active', 'aliases': [], 'iptv': 'BBCOne.uk'},
    {'id': 'ch_bb2', 'name': 'BBC Two', 'country': 'uk', 'status': 'active', 'aliases': []},
    {'id': 'ch_m6a', 'name': 'M6', 'country': 'fr', 'status': 'active', 'aliases': []},
    {'id': 'ch_m6b', 'name': 'M6', 'country': 'fr', 'status': 'active', 'aliases': []},   # same name: ambiguous
    {'id': 'ch_old', 'name': 'Old', 'country': 'fr', 'status': 'closed', 'aliases': []},
    {'id': 'ch_f3a', 'name': 'France 3 Alsace', 'country': 'fr', 'status': 'active', 'aliases': [],
     'iptv': 'France3.fr@Alsace', 'iptv_ids': ['France3.fr@Alsace', 'France3Alsace.fr']},   # a feed, a former ID
    {'id': 'ch_ren', 'name': 'Renamed', 'country': 'fr', 'status': 'merged', 'parent': 'ch_fr2', 'aliases': []},
]}
ALIASES = [('iptv-epg-fr', 'Deux.fr', 'ch_fr2'),        # reviewed
           ('iptv-epg-fr', 'Gone.fr', 'ch_old'),        # a closed channel: dead
           ('iptv-epg-fr', 'Ren.fr', 'ch_ren')]         # a merged channel: followed to ch_fr2


@pytest.fixture
def reg():
    return mapping.build(CHANNELS, ALIASES)
