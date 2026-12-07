import pytest

from worldwide_tv_epg import ledger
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


@pytest.fixture(autouse=True)
def no_gate(tmp_path, monkeypatch):
    """The tests never see the gate, cases or ledger of the working copy: review.sh runs them in the workflow's
    checkout, where the gate of the review is open (review of 2026-12-07: two tests refused for a missing --case)."""
    monkeypatch.setattr(ledger, 'GATE', tmp_path / 'no-gate')
    monkeypatch.setattr(ledger, 'CASES', tmp_path / 'no-gate' / 'cases.json')
    monkeypatch.setattr(ledger, 'LEDGER', tmp_path / 'no-gate' / 'decisions.jsonl')
