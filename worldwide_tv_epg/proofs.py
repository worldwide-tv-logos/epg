"""Proof pages checked by the workflow, not by the reviewer: a decision that takes something away (class B,
ledger.py) is merged only when its page

1. answers (HTTP 200 after redirects, within TIMEOUT seconds, at most MAX_BYTES),
2. is not one of the feeds the case is about (a feed cannot prove itself right or wrong),
3. shows what the case is about: one of its `terms` (the channel's name, the channels of a shifted feed), compared
   as match keys ("France 2" is found in "FRANCE 2 - programme TV").

A page that cannot be read (403 of a site that refuses robots, timeout) proves nothing: the decision is put back and
the case comes back at a later review."""
from __future__ import annotations

import hashlib
import html
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from worldwide_tv_epg import config
from worldwide_tv_epg.text import match_key

TIMEOUT = 20
MAX_BYTES = 5_000_000
_TAG = re.compile(r'<(script|style)\b.*?</\1>|<[^>]+>', re.S | re.I)


@dataclass
class Page:
    status: int
    body: bytes = b''
    url: str = ''
    error: str = ''


@dataclass
class Result:
    ok: bool
    why: str
    sha256: str = ''


def fetch(url: str) -> Page:
    req = urllib.request.Request(url, headers={'User-Agent': config.USER_AGENT, 'Accept': 'text/html,*/*'})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:           # noqa: S310 - http(s) only (ledger)
            return Page(r.status, r.read(MAX_BYTES), r.geturl())
    except urllib.error.HTTPError as exc:
        return Page(exc.code, error=f'HTTP {exc.code}')
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return Page(0, error=str(getattr(exc, 'reason', exc))[:120])


def host(url: str) -> str:
    h = (urlparse(url).hostname or '').lower()
    return h[4:] if h.startswith('www.') else h


def text_of(body: bytes) -> str:
    return html.unescape(_TAG.sub(' ', body.decode('utf-8', 'replace')))


def check(proof: str, terms: list[str], feed_hosts: set[str], fetcher=fetch) -> Result:
    if not re.match(r'^https?://', proof or ''):
        return Result(False, 'no proof page')
    h = host(proof)
    if h in feed_hosts or any(h.endswith('.' + f) for f in feed_hosts):
        return Result(False, f'{h} is a feed of the case: it cannot prove itself')
    page = fetcher(proof)
    if page.status != 200:
        return Result(False, f'page not readable ({page.error or page.status})')
    digest = hashlib.sha256(page.body).hexdigest()
    keys = [k for k in (match_key(t) for t in terms) if len(k) >= 3]
    if keys:
        found = match_key(text_of(page.body))
        if not any(k in found for k in keys):
            return Result(False, 'the page does not name ' + ' / '.join(terms[:3]), digest)
    return Result(True, 'page read, ' + (f'names {next(t for t in terms if match_key(t) in found)}' if keys
                                         else 'nothing to look for'), digest)
