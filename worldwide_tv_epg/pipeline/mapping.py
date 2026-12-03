"""Mapping of guide channels to the channel IDs of the registry of worldwide-tv-logos/database (`channels.json`, our
only source of channel IDs). The registry holds the channels; this repository holds the mapping of its sources to
them. A guide channel maps to a registry channel, in this order:

1. **alias**: its guide ID is in `mapping/aliases.csv` (source, guide ID, channel), set by review or proven by the
   programmes; an alias to a merged channel follows it to the channel it merged into; an alias to `none` maps the
   guide channel to nothing (its guide is a filler, or another channel than its ID or name says);
2. **iptv-org ID**: its guide ID is one of the iptv-org IDs of one registry channel (`iptv_ids`: iptv-epg uses them;
   a grabber's "X@SD" or "X@HD" is channel X);
3. **name**, the country prefix dropped ("UK - BBC One"), among the registry channels of the source's countries, in
   three steps, the first that finds anything deciding:
   - the main name of a channel (its name, or its iptv-org ID without the country: "TF1" for TF1.fr), quality marks
     kept ("Cinemax West" and "Cinemax West HD" are two channels);
   - the main name word by word, quality marks dropped, a number joined to its word ("TSN 2 HD" / "TSN2"), and
     again without a final "TV" ("Bloomberg TV" / "Bloomberg", "History.TV" / "History"); words stay apart ("On E"
     is not "One");
   - another name of a channel, quality marks aside.
   A timeshift ("TF1 +1") is never its channel (its programmes are an hour late): only a registry channel of that
   name.

Nothing is guessed: a name shared by several channels maps to nothing, and a later step is not tried. A wrong or
missing mapping is fixed here, by an alias (`mapping/aliases.csv`)."""
import csv
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from worldwide_tv_epg import config
from worldwide_tv_epg.net import Downloader
from worldwide_tv_epg.text import match_key

ROOT = Path(__file__).resolve().parent.parent.parent
ALIASES = ROOT / 'mapping' / 'aliases.csv'

_PREFIX = re.compile(r'^[A-Z]{2,3}\s+-\s+')     # "UK - BBC One", "IE - RTÉ One"
_MAIN_FEED = re.compile(r'@(SD|HD)$')           # the iptv-org grabbers write "SRF1.ch@SD": the channel itself
                                                # ("@West", "@Germany"... are other feeds, never stripped)
_BARE = re.compile(r'(?:[\s.]+(?:tv|hd|fhd|uhd|4k|sd))+\s*$', re.I)

ALIAS, IPTV, NAME = 'alias', 'iptv-org ID', 'name'
NONE = 'none'           # the channel of an alias that maps a guide channel to nothing (a filler, another channel)


def words_key(name: str) -> str:
    """A name reduced to its words, spaces kept ("On E" and "One" stay apart) but a number joined to the word before
    or after it ("TSN 2" and "TSN2"), quality marks dropped."""
    s = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    s = re.sub(r'\b(hd|fhd|uhd|4k|sd)\b', ' ', s.replace('&', ' and ').replace('+', ' plus '))
    s = ' '.join(re.findall(r'[a-z0-9]+', s))
    return re.sub(r'(?<=[a-z]) (?=\d)|(?<=\d) (?=[a-z])', '', s)


def bare_key(name: str) -> str:
    """The words of a name without a final quality mark or "TV"; '' when nothing is dropped."""
    bare = _BARE.sub('', name)
    return words_key(bare) if bare != name and bare.strip() else ''


@dataclass
class Registry:
    channels: dict[str, dict] = field(default_factory=dict)                  # ch_ id -> channel record (active)
    aliases: dict[tuple[str, str], str] = field(default_factory=dict)        # (source, guide id) -> ch_ id
    by_iptv: dict[str, str] = field(default_factory=dict)                    # iptv-org id (lower case) -> ch_ id
    by_name: dict[tuple[str, str], set[str]] = field(default_factory=dict)   # (country, main name key) -> ch_ ids
    by_bare: dict[tuple[str, str], set[str]] = field(default_factory=dict)   # (country, bare main name key)
    by_other: dict[tuple[str, str], set[str]] = field(default_factory=dict)  # (country, other name key)
    dead_aliases: list[tuple[str, str, str]] = field(default_factory=list)   # aliases to no active channel
    # closed channels of the registry, found only by a sure way (alias, iptv-org ID, main name): a guide channel that
    # still has programmes for one of them is reported (mapping.json `closed`), the registry may be wrong
    closed: dict[str, dict] = field(default_factory=dict)
    closed_by_key: dict[tuple[str, str], set[str]] = field(default_factory=dict)  # ('', iptv id) or (country, name)
    closed_aliases: dict[tuple[str, str], str] = field(default_factory=dict)

    def closed_match(self, source: str, guide_id: str, names: list[str], countries: tuple[str, ...]) -> str | None:
        """The closed channel a guide channel mapped to nothing stands for, when only one is found."""
        if found := self.closed_aliases.get((source, guide_id)):
            return found
        ids = (self.closed_by_key.get(('', guide_id.lower()), set())
               | self.closed_by_key.get(('', _MAIN_FEED.sub('', guide_id).lower()), set()))
        if not ids:
            for n in names:
                k = match_key(_PREFIX.sub('', n), keep_quality=True)
                for cc in countries:
                    ids |= self.closed_by_key.get((cc, k), set()) if k else set()
        return next(iter(ids)) if len(ids) == 1 else None

    def how(self, source: str, guide_id: str, names: list[str], countries: tuple[str, ...]) -> tuple[str, str] | None:
        """(channel, how it was found) for a guide channel, or None."""
        if found := self.aliases.get((source, guide_id)):
            return (found, ALIAS) if found != NONE else None
        found = self.by_iptv.get(guide_id.lower()) or self.by_iptv.get(_MAIN_FEED.sub('', guide_id).lower())
        if found:
            return found, IPTV
        clean = list(dict.fromkeys(_PREFIX.sub('', n) for n in names))
        exact = [match_key(n, keep_quality=True) for n in clean]
        loose = [k for n in clean for k in (words_key(n), bare_key(n))]
        for table, keys in ((self.by_name, exact), (self.by_bare, loose),
                            (self.by_other, [match_key(n) for n in clean])):
            ids: set[str] = set()
            for k in filter(None, keys):
                for cc in countries:
                    ids |= table.get((cc, k), set())
            if len(ids) == 1:
                return next(iter(ids)), NAME
            if ids:                                     # several channels: nothing is guessed
                return None
        return None

    def resolve(self, source: str, guide_id: str, names: list[str], countries: tuple[str, ...]) -> str | None:
        found = self.how(source, guide_id, names, countries)
        return found[0] if found else None


def feed_mapping(reg: Registry, feed, guide) -> dict:
    """The mapping of every guide channel of a feed, as published (mapping.json): {mapped: {guide ID: [channel, how]},
    unmapped: {guide ID: name}, closed: {guide ID: closed channel}} (`closed`: unmapped guide channels that stand
    for a closed channel of the registry)."""
    out: dict = {'mapped': {}, 'unmapped': {}, 'closed': {}}
    for gid in sorted(guide.programmes):
        names = guide.names.get(gid, [])
        if found := reg.how(feed.id, gid, names, feed.countries):
            out['mapped'][gid] = list(found)
        else:
            out['unmapped'][gid] = names[0] if names else ''
            if reg.aliases.get((feed.id, gid)) != NONE and (cid := reg.closed_match(feed.id, gid, names,
                                                                                    feed.countries)):
                out['closed'][gid] = cid
    return out


def read_aliases(path: Path = ALIASES) -> list[tuple[str, str, str]]:
    with path.open(encoding='utf-8', newline='') as f:
        return [(r['source'], r['guide_id'], r['channel']) for r in csv.DictReader(f)]


def build(channels_json: dict, aliases: list[tuple[str, str, str]] = ()) -> Registry:
    reg = Registry()
    every = {c['id']: c for c in channels_json.get('channels', [])}
    by_iptv: dict[str, set[str]] = defaultdict(set)
    by_name: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_bare: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_other: dict[tuple[str, str], set[str]] = defaultdict(set)
    closed_by_key: dict[tuple[str, str], set[str]] = defaultdict(set)
    for c in every.values():
        if c.get('status') == 'closed':
            reg.closed[c['id']] = c
            for ident in c.get('iptv_ids') or ([c['iptv']] if c.get('iptv') else []):
                closed_by_key[('', ident.lower())].add(c['id'])
            if k := match_key(c.get('name', ''), keep_quality=True):
                closed_by_key[(c.get('country', ''), k)].add(c['id'])
        if c.get('status') != 'active':
            continue
        reg.channels[c['id']] = c
        for ident in c.get('iptv_ids') or ([c['iptv']] if c.get('iptv') else []):
            by_iptv[ident.lower()].add(c['id'])
        cc = c.get('country', '')
        idents = c.get('iptv_ids') or [c.get('iptv') or '']
        main = [c.get('name', '')] + [i.split('.')[0] for i in idents if '@' not in i]
        for n in filter(None, main):
            if k := match_key(n, keep_quality=True):
                by_name[(cc, k)].add(c['id'])
            for k in filter(None, (words_key(n), bare_key(n))):
                by_bare[(cc, k)].add(c['id'])
        for n in c.get('aliases') or []:
            if k := match_key(n):
                by_other[(cc, k)].add(c['id'])
    reg.by_iptv = {k: next(iter(v)) for k, v in by_iptv.items() if len(v) == 1}
    reg.by_name, reg.by_bare, reg.by_other = dict(by_name), dict(by_bare), dict(by_other)
    reg.closed_by_key = dict(closed_by_key)
    for source, guide_id, cid in aliases:
        seen = set()
        while cid in every and every[cid].get('status') == 'merged' and every[cid].get('parent') and cid not in seen:
            seen.add(cid)
            cid = every[cid]['parent']
        if cid in reg.channels or cid == NONE:
            reg.aliases[(source, guide_id)] = cid
        else:
            reg.dead_aliases.append((source, guide_id, cid))
            if cid in reg.closed:
                reg.closed_aliases[(source, guide_id)] = cid
    return reg


def load(downloader: Downloader, base_url: str = config.REGISTRY_URL, aliases: Path = ALIASES) -> Registry:
    channels = json.loads(downloader.get('registry/channels.json', f'{base_url}/channels.json'))
    return build(channels, read_aliases(aliases))
