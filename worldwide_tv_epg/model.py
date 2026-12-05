"""The internal format, the same for every source: a guide is channels (by the source's own IDs) and programmes.

A programme keeps everything a source gives about it (XMLTV): titles, description, categories, episode, images,
credits, year, countries, ratings, keywords and flags. Empty fields are left out of the published JSON."""
from dataclasses import dataclass, field
from datetime import datetime

CREDITS = ('director', 'actor', 'writer', 'adapter', 'producer', 'composer', 'editor', 'presenter', 'commentator',
           'guest')                 # the XMLTV order
FLAGS = ('new', 'live', 'premiere', 'previously_shown')


@dataclass(frozen=True)
class Programme:
    start: datetime                 # always timezone-aware, UTC
    stop: datetime | None
    title: str
    subtitle: str = ''
    desc: str = ''
    categories: tuple[str, ...] = ()
    episode: str = ''               # onscreen numbering ("S02E05", "S1 E3"), or written from episode_ns
    icon: str = ''                  # the main image
    episode_ns: str = ''            # XMLTV numbering, from 0: "1.4." is season 2, episode 5
    images: tuple[str, ...] = ()    # other images (posters, backdrops), the main one excluded
    credits: tuple[tuple[str, tuple[str, ...]], ...] = ()   # (kind, names) in CREDITS order; "Name (Role)"
    date: str = ''                  # year (or date) of production
    countries: tuple[str, ...] = ()
    ratings: tuple[tuple[str, str], ...] = ()        # (system, value): age ratings ("CSA", "-10")
    star_ratings: tuple[tuple[str, str], ...] = ()   # (system, value): "IMDb", "7.2"
    keywords: tuple[str, ...] = ()
    review: str = ''
    quality: str = ''               # video quality ("HD")
    flags: tuple[str, ...] = ()     # of FLAGS
    approx: bool = False            # guide inherited from a channel with a close schedule only (pipeline/derive.py)

    def to_dict(self) -> dict:
        d = {'start': self.start.isoformat().replace('+00:00', 'Z'),
             'stop': self.stop.isoformat().replace('+00:00', 'Z') if self.stop else None, 'title': self.title,
             'subtitle': self.subtitle, 'desc': self.desc, 'categories': list(self.categories),
             'episode': self.episode, 'episode_ns': self.episode_ns, 'icon': self.icon, 'images': list(self.images),
             'credits': {kind: list(names) for kind, names in self.credits}, 'date': self.date,
             'countries': list(self.countries),
             'ratings': [{'system': s, 'value': v} for s, v in self.ratings],
             'star_ratings': [{'system': s, 'value': v} for s, v in self.star_ratings],
             'keywords': list(self.keywords), 'review': self.review, 'quality': self.quality,
             **{f: True for f in self.flags}, 'approx': self.approx or None}
        return {k: v for k, v in d.items() if v not in ('', [], {}, None) or k in ('start', 'title')}

    @classmethod
    def from_dict(cls, d: dict) -> 'Programme':
        def when(v):
            return datetime.fromisoformat(v.replace('Z', '+00:00')) if v else None

        def pairs(items):
            return tuple((i.get('system', ''), i.get('value', '')) for i in items or [])
        return cls(start=when(d['start']), stop=when(d.get('stop')), title=d.get('title', ''),
                   subtitle=d.get('subtitle', ''), desc=d.get('desc', ''), categories=tuple(d.get('categories', [])),
                   episode=d.get('episode', ''), icon=d.get('icon', ''), episode_ns=d.get('episode_ns', ''),
                   images=tuple(d.get('images', [])),
                   credits=tuple((k, tuple(d['credits'][k])) for k in CREDITS if d.get('credits', {}).get(k)),
                   date=d.get('date', ''), countries=tuple(d.get('countries', [])),
                   ratings=pairs(d.get('ratings')), star_ratings=pairs(d.get('star_ratings')),
                   keywords=tuple(d.get('keywords', [])), review=d.get('review', ''), quality=d.get('quality', ''),
                   flags=tuple(f for f in FLAGS if d.get(f)), approx=bool(d.get('approx')))


@dataclass
class Guide:
    names: dict[str, list[str]] = field(default_factory=dict)              # source channel id -> display names
    programmes: dict[str, list[Programme]] = field(default_factory=dict)   # source channel id -> programmes
