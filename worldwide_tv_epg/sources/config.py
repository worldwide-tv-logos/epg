"""The guide sources, declared as data in `sources/` (see docs/adding-a-source.md):

    sources/providers.toml             the providers, and the commit of the iptv-org/epg grabbers
    sources/<country>/<provider>.toml  the feeds of a provider for a country
    sources/<country>/<feed id>.channels.xml   the channel list of a feed of kind "iptv-org"

providers.toml:

    [grabber]
    repository = "iptv-org/epg"
    commit = "c91ce94f..."   # the grabbers' commit, tested
    days = 3                 # how the websites are read, for every grabbed provider (each can set its own):
    max_connections = 2      #   days ahead, requests at the same time,
    timeout = 30             #   seconds before a request is given up

    [provider.iptv-epg]
    name = "IPTV-EPG.org"
    kind = "xmltv"           # the reader of its files (sources/__init__.py)
    rank = 1                 # preference between providers when two cover a channel equally well (1 first)
    role = "main"            # "main", or "fallback": used for a channel only when no main feed gives it
    language = "fr"          # default language of titles and descriptions, a feed can set its own
    time_offset = 0          # hours to add to the times of its files (a source whose times are wrong), default 0

sources/fr/iptv-epg.toml (the folder is the first country of each feed, the file name the provider):

    [[feed]]
    id = "iptv-epg-fr"       # the source of its guide aliases (mapping/aliases.csv): never changed
    url = "https://iptv-epg.org/files/epg-fr.xml.gz"
    countries = ["fr"]       # where its channels are looked for when matching by name; the folder is the first
    language = "fr"          # optional
    time_offset = 1          # optional: this feed's own offset (a feed of the provider whose times are wrong)

A provider of kind "iptv-org" can set its own `days`, `max_connections` or `timeout` (a slow website, one that
refuses many requests at once), and `delay`: seconds between two requests of the grabber, instead of its site
config's (a website that answers 503 past some requests a minute). A feed of a provider of kind "iptv-org" has no
`url`: a grabber of iptv-org/epg reads the website for the channels of `<feed id>.channels.xml`, next to it, and
writes an XMLTV file that the pass reads (`--grabbed`).

Feeds are used in order: by rank, then provider name (its key), then country folder, then their order in the file.
"""
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

KINDS = ('xmltv', 'iptv-org')
ROLES = ('main', 'fallback')
PROVIDERS = 'providers.toml'
_ID = re.compile(r'^[a-z0-9][a-z0-9-]*$')
_CC = re.compile(r'^[a-z]{2}$')
_COMMIT = re.compile(r'^[0-9a-f]{40}$')
GRAB = {'days': (1, 7), 'max_connections': (1, 10), 'timeout': (5, 300), 'delay': (0, 60)}  # grab settings: range
OPTIONAL = {'delay'}       # grab settings [grabber] may leave out (delay: the grabber's site config by default)


@dataclass(frozen=True)
class Feed:
    id: str
    url: str               # '' for a grabbed feed
    countries: tuple[str, ...]
    language: str
    provider: str          # provider key (providers.toml, and the name of its feed files)
    name: str              # provider name
    kind: str
    rank: int
    role: str
    time_offset: float     # hours
    channels: str = ''     # grabbed feed: its channel list, relative to the repository root
    file: str = ''         # the file declaring it, relative to the repository root
    grab: tuple[tuple[str, int], ...] = ()   # grabbed feed: its settings (days, max_connections, timeout, delay)
    min_channels: int = 0  # fewest channels a pass must read (0: one, or half of a grabbed feed's channel list)

    @property
    def grabbed(self) -> bool:
        return self.kind == 'iptv-org'


@dataclass(frozen=True)
class Grabber:
    repository: str
    commit: str
    settings: tuple[tuple[str, int], ...] = ()     # the default grab settings (GRAB)


class SourceError(ValueError):
    pass


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as exc:
        raise SourceError(f'{path.name}: {exc}') from None


def _settings(d: dict, where: str, required: bool) -> dict[str, int]:
    out = {}
    for k, (low, high) in GRAB.items():
        if k not in d:
            if required and k not in OPTIONAL:
                raise SourceError(f'{where}: missing {k}')
            continue
        v = d[k]
        if not isinstance(v, int) or isinstance(v, bool) or not low <= v <= high:
            raise SourceError(f'{where}: {k} must be a whole number from {low} to {high}')
        out[k] = v
    return out


def _offset(value, where: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool) or abs(value) > 24:
        raise SourceError(f'{where}: time_offset must be a number of hours between -24 and 24')
    return float(value)


def _providers(folder: Path) -> dict[str, dict]:
    path = folder / PROVIDERS
    if not path.is_file():
        raise SourceError(f'{PROVIDERS} not found in {folder}')
    data = _toml(path)
    unknown = set(data) - {'grabber', 'provider'}
    if unknown:
        raise SourceError(f'{PROVIDERS}: unknown table {sorted(unknown)}')
    out = {}
    for key, p in data.get('provider', {}).items():
        where = f'{PROVIDERS}: provider {key}'
        if not _ID.match(key):
            raise SourceError(f'{where}: invalid key')
        unknown = set(p) - {'name', 'kind', 'rank', 'role', 'language', 'time_offset', *GRAB}
        if unknown:
            raise SourceError(f'{where}: unknown provider setting {sorted(unknown)}')
        if p.get('kind') != 'iptv-org' and set(p) & set(GRAB):
            raise SourceError(f'{where}: {sorted(set(p) & set(GRAB))} only for a provider of kind iptv-org')
        _settings(p, where, required=False)
        if not p.get('name'):
            raise SourceError(f'{where}: missing provider name')
        if p.get('kind') not in KINDS:
            raise SourceError(f'{where}: kind must be one of {KINDS}')
        rank, role = p.get('rank'), p.get('role', 'main')
        if not isinstance(rank, int) or isinstance(rank, bool) or rank < 1:
            raise SourceError(f'{where}: rank must be a whole number from 1')
        if role not in ROLES:
            raise SourceError(f'{where}: role must be one of {ROLES}')
        _offset(p.get('time_offset', 0), where)
        out[key] = p
    if not out:
        raise SourceError(f'{PROVIDERS}: no provider ([provider.<key>])')
    return out


def grabber(folder: Path) -> Grabber:
    """The iptv-org/epg commit that grabs the feeds of kind "iptv-org"."""
    g = _toml(Path(folder) / PROVIDERS).get('grabber')
    if not isinstance(g, dict) or not g.get('repository') or not _COMMIT.match(str(g.get('commit', ''))):
        raise SourceError(f'{PROVIDERS}: [grabber] needs repository and a full commit (40 hex characters)')
    unknown = set(g) - {'repository', 'commit', *GRAB}
    if unknown:
        raise SourceError(f'{PROVIDERS}: [grabber]: unknown setting {sorted(unknown)}')
    settings = _settings(g, f'{PROVIDERS}: [grabber]', required=True)
    return Grabber(repository=g['repository'], commit=g['commit'], settings=tuple(settings.items()))


def _feeds(path: Path, key: str, p: dict, root: Path, defaults: dict[str, int]) -> list[Feed]:
    cc, rel = path.parent.name, path.relative_to(root).as_posix()
    feeds = []
    for i, f in enumerate(_toml(path).get('feed', []), 1):
        unknown = set(f) - {'id', 'url', 'countries', 'language', 'time_offset', 'min_channels'}
        if unknown:
            raise SourceError(f'{rel}: feed #{i}: unknown setting {sorted(unknown)}')
        fid, countries, url = f.get('id', ''), f.get('countries', []), f.get('url', '')
        least = f.get('min_channels', 0)
        if not isinstance(least, int) or isinstance(least, bool) or least < 0:
            raise SourceError(f'{rel}: feed #{i}: min_channels must be a whole number from 0')
        if not _ID.match(fid):
            raise SourceError(f'{rel}: feed #{i}: invalid id {fid!r}')
        if not countries or not all(isinstance(c, str) and _CC.match(c) for c in countries):
            raise SourceError(f'{fid}: countries must be lowercase two-letter codes')
        if countries[0] != cc:
            raise SourceError(f'{fid}: in sources/{cc}/, so its first country must be {cc}')
        offset = _offset(f.get('time_offset', p.get('time_offset', 0)), fid)
        channels, grab = '', ()
        if p['kind'] == 'iptv-org':
            grab = tuple({**defaults, **_settings(p, key, required=False)}.items())
            if url:
                raise SourceError(f'{fid}: a grabbed feed has no `url` (its channel list is {fid}.channels.xml)')
            if not (path.parent / f'{fid}.channels.xml').is_file():
                raise SourceError(f'{fid}: sources/{cc}/{fid}.channels.xml not found')
            channels = f'{path.parent.relative_to(root).as_posix()}/{fid}.channels.xml'
        elif not url.startswith('https://'):
            raise SourceError(f'{fid}: the URL must use https')
        feeds.append(Feed(id=fid, url=url, countries=tuple(countries),
                          language=f.get('language', p.get('language', '')), provider=key, name=p['name'],
                          kind=p['kind'], rank=p['rank'], role=p.get('role', 'main'), time_offset=offset,
                          channels=channels, file=rel, grab=grab, min_channels=least))
    if not feeds:
        raise SourceError(f'{rel}: no feed ([[feed]])')
    return feeds


def load(folder: Path) -> list[Feed]:
    folder = Path(folder)
    providers = _providers(folder)
    grabbed = any(p['kind'] == 'iptv-org' for p in providers.values())
    defaults = dict(grabber(folder).settings) if grabbed else {}
    feeds: list[Feed] = []
    used = set()
    for path in sorted(folder.glob('*/*.toml'), key=lambda p: (p.stem, p.parent.name)):
        if not _CC.match(path.parent.name):
            raise SourceError(f'{path.parent.name}/: a folder of sources/ is a two-letter country code')
        if path.stem not in providers:
            raise SourceError(f'{path.parent.name}/{path.name}: no provider {path.stem} in {PROVIDERS}')
        used.add(path.stem)
        for f in _feeds(path, path.stem, providers[path.stem], folder.parent, defaults):
            if any(o.id == f.id for o in feeds):
                raise SourceError(f'{f.id}: duplicate feed id')
            feeds.append(f)
    unused = set(providers) - used
    if unused:
        raise SourceError(f'{PROVIDERS}: provider without a feed {sorted(unused)}')
    stray = [p.name for p in folder.glob('*/*') if p.suffix != '.toml' and not p.name.endswith('.channels.xml')]
    lists = {f.channels.rsplit('/', 1)[-1] for f in feeds if f.channels}
    stray += [p.name for p in folder.glob('*/*.channels.xml') if p.name not in lists]
    if stray:
        raise SourceError(f'files of no feed in sources/: {sorted(stray)}')
    return sorted(feeds, key=lambda f: (f.rank, f.provider))    # stable: country folder, then file order
