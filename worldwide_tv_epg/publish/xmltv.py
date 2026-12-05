"""XMLTV writer: a guide of registry channels, for IPTV players."""
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

from worldwide_tv_epg.model import Programme


def logo(channel: dict) -> str:
    """The logo given with a channel: the version for dark screens when the registry has one."""
    return channel.get('logo_white') or channel.get('logo') or ''


def _xmltv_time(when: datetime) -> str:
    return when.astimezone(UTC).strftime('%Y%m%d%H%M%S +0000')


def derived_note(info: dict) -> str:
    """A derived guide (pipeline/derive.py) in words, for the XMLTV comment."""
    if 'timeshift' in info:
        return f" guide of {info['from']} shifted by {info['timeshift']} h "
    return f" guide of {info['from']}{' (approximate)' if info.get('kind') == 'approx' else ''} "


def xmltv(channels: list[dict], programmes: dict[str, list[Programme]],
          derived: dict[str, dict] | None = None) -> bytes:
    tv = ET.Element('tv', {'generator-info-name': 'worldwide-tv-epg'})
    for c in channels:
        ch = ET.SubElement(tv, 'channel', {'id': c['id']})
        if derived and c['id'] in derived:
            ch.append(ET.Comment(derived_note(derived[c['id']])))
        ET.SubElement(ch, 'display-name').text = c.get('name', c['id'])
        if logo(c):
            ET.SubElement(ch, 'icon', {'src': logo(c)})
    for c in channels:
        for p in programmes.get(c['id'], []):
            attrs = {'start': _xmltv_time(p.start), 'channel': c['id']}
            if p.stop:
                attrs['stop'] = _xmltv_time(p.stop)
            _programme(ET.SubElement(tv, 'programme', attrs), p)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(tv, encoding='utf-8')


def _add(parent: ET.Element, tag: str, text: str = '', **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, tag, attrs)
    if text:
        el.text = text
    return el


def _programme(el: ET.Element, p: Programme) -> None:
    """Every field of the programme, in the order of the XMLTV DTD."""
    _add(el, 'title', p.title)
    if p.subtitle:
        _add(el, 'sub-title', p.subtitle)
    if p.desc:
        _add(el, 'desc', p.desc)
    if p.credits:
        credits = _add(el, 'credits')
        for kind, names in p.credits:
            for name in names:
                _add(credits, kind, name)
    if p.date:
        _add(el, 'date', p.date)
    for cat in p.categories:
        _add(el, 'category', cat)
    for word in p.keywords:
        _add(el, 'keyword', word)
    if p.icon:
        _add(el, 'icon', src=p.icon)
    for country in p.countries:
        _add(el, 'country', country)
    if p.episode_ns:
        _add(el, 'episode-num', p.episode_ns, system='xmltv_ns')
    if p.episode:
        _add(el, 'episode-num', p.episode, system='onscreen')
    if p.quality:
        _add(_add(el, 'video'), 'quality', p.quality)
    for flag in ('previously_shown', 'premiere', 'new', 'live'):
        if flag in p.flags:
            _add(el, flag.replace('_', '-'))
    for tag, ratings in (('rating', p.ratings), ('star-rating', p.star_ratings)):
        for system, value in ratings:
            _add(_add(el, tag, **({'system': system} if system else {})), 'value', value)
    if p.review:
        _add(el, 'review', p.review, type='text')
    for url in p.images:
        _add(el, 'image', url)
