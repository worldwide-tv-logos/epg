"""Reader of XMLTV files (plain, gzip or xz), the format of most public guide sources."""
import gzip
import lzma
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO

from worldwide_tv_epg.model import CREDITS, FLAGS, Guide, Programme


def decompress(raw: bytes) -> bytes:
    if raw[:2] == b'\x1f\x8b':
        return gzip.decompress(raw)
    if raw[:6] == b'\xfd7zXZ\x00':
        return lzma.decompress(raw)
    return raw


def parse_time(value: str) -> datetime | None:
    """XMLTV time ("20261124193000 +0100"), returned in UTC; None when unreadable."""
    value = (value or '').strip()
    digits = value.split(' ')[0]
    if len(digits) < 8 or not digits.isdigit():     # XMLTV allows truncated times ("2026112421")
        return None
    try:
        when = datetime.strptime(digits[:14].ljust(14, '0'), '%Y%m%d%H%M%S')
    except ValueError:
        return None
    tz = UTC
    offset = value[len(digits):].strip()
    if len(offset) == 5 and offset[0] in '+-' and offset[1:].isdigit():
        delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
        tz = timezone(delta if offset[0] == '+' else -delta)
    return when.replace(tzinfo=tz).astimezone(UTC)


def _text(elem: ET.Element, tag: str, language: str) -> str:
    found = elem.findall(tag)
    if not found:
        return ''
    best = next((e for e in found if e.get('lang') == language), found[0])
    return (best.text or '').strip()


def _all(elem: ET.Element, tag: str, language: str) -> tuple[str, ...]:
    """Texts of a repeated element, those in the feed's language when it gives several languages."""
    found = [e for e in elem.findall(tag) if (e.text or '').strip()]
    if language and any(e.get('lang') == language for e in found):
        found = [e for e in found if e.get('lang') in (language, None)]
    return tuple(dict.fromkeys(e.text.strip() for e in found))


def onscreen(ns: str) -> str:
    """"S2 E5" from XMLTV numbering ("1.4." or "1.4/10.0/1": season, episode, part, all from 0)."""
    parts = [p.split('/')[0].strip() for p in (ns.split('.') + ['', ''])[:2]]
    season, episode = (int(p) + 1 if p.isdigit() else None for p in parts)
    return ' '.join(x for x in (f'S{season}' if season else '', f'E{episode}' if episode else '') if x)


def _episode(elem: ET.Element) -> tuple[str, str]:
    """(onscreen numbering, XMLTV numbering). An episode-num without a system is the onscreen one (iptv-epg)."""
    shown = ns = ''
    for e in elem.findall('episode-num'):
        text, system = (e.text or '').strip(), e.get('system', 'onscreen')
        if system == 'xmltv_ns' and not ns:
            ns = text
        elif system == 'onscreen' and not shown:
            shown = text
    return shown or (onscreen(ns) if ns else ''), ns


def _credits(elem: ET.Element) -> tuple[tuple[str, tuple[str, ...]], ...]:
    c = elem.find('credits')
    if c is None:
        return ()
    names: dict[str, list[str]] = {}
    for person in c:
        name = (person.text or '').strip()
        if person.tag in CREDITS and name:
            role = (person.get('role') or '').strip()
            names.setdefault(person.tag, []).append(f'{name} ({role})' if role and role not in name else name)
    return tuple((k, tuple(dict.fromkeys(names[k]))) for k in CREDITS if k in names)


def _ratings(elem: ET.Element, tag: str) -> tuple[tuple[str, str], ...]:
    out = []
    for r in elem.findall(tag):
        value = (r.findtext('value') or '').strip()
        if value:
            out.append(((r.get('system') or '').strip(), value))
    return tuple(dict.fromkeys(out))


def _images(elem: ET.Element) -> tuple[str, tuple[str, ...]]:
    """The main image (first icon, else first image) and the other ones, without repeats."""
    urls = [i.get('src', '').strip() for i in elem.findall('icon')] + \
           [(i.text or '').strip() for i in elem.findall('image')]
    urls = list(dict.fromkeys(u for u in urls if u.startswith(('http://', 'https://'))))
    return (urls[0], tuple(urls[1:])) if urls else ('', ())


def programme(elem: ET.Element, start: datetime, title: str, language: str) -> Programme:
    episode, episode_ns = _episode(elem)
    icon, images = _images(elem)
    reviews = [r for r in elem.findall('review') if r.get('type', 'text') == 'text' and (r.text or '').strip()]
    return Programme(
        start=start, stop=parse_time(elem.get('stop', '')), title=title,
        subtitle=_text(elem, 'sub-title', language), desc=_text(elem, 'desc', language),
        categories=_all(elem, 'category', language), episode=episode, icon=icon, episode_ns=episode_ns,
        images=images, credits=_credits(elem), date=(elem.findtext('date') or '').strip(),
        countries=_all(elem, 'country', language), ratings=_ratings(elem, 'rating'),
        star_ratings=_ratings(elem, 'star-rating'), keywords=_all(elem, 'keyword', language),
        review=reviews[0].text.strip() if reviews else '',
        quality=(elem.findtext('video/quality') or '').strip(),
        flags=tuple(f for f in FLAGS if elem.find(f.replace('_', '-')) is not None))


def parse(raw: bytes, language: str = '') -> Guide:
    guide = Guide()
    for _, elem in ET.iterparse(BytesIO(decompress(raw)), events=('end',)):
        if elem.tag == 'channel':
            cid = elem.get('id')
            if cid:
                guide.names[cid] = [(d.text or '').strip() for d in elem.findall('display-name') if d.text]
            elem.clear()
        elif elem.tag == 'programme':
            cid, start = elem.get('channel'), parse_time(elem.get('start', ''))
            title = _text(elem, 'title', language)
            if cid and start and title:
                guide.programmes.setdefault(cid, []).append(programme(elem, start, title, language))
            elem.clear()
    return guide
