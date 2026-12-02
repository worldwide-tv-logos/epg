"""Do the feeds that give the same channel agree? When two feeds map to one channel, their programmes of the coming
hours are compared every STEP: at each time, the title on air in the chosen feed is looked for among the titles of
the other feed around that time (TOLERANCE: the sources do not start programmes at the same minute). A programme of
the same distinctive slot (same start and stop) also agrees, as titles differ between languages.

Two kinds of disagreement:
- a pair under SHIFT_CHECK that agrees (SHIFT_AGREE) once the other feed's times are moved by whole hours (SHIFTS):
  one of the two feeds has a wrong time offset;
- a pair that agrees at less than ALERT of the compared times otherwise: one of the two feeds is mapped to the
  wrong channel (a wrong guide alias in the registry: RTS 1 given the guide of RTS 2) or gives another edition
  (the UHD feed, another country's).

Nothing is decided here: disagreements are reported (status.json, `epg check`) and fixed in the registry or in the
provider file. A feed without a real guide in the window (fewer than MIN_TITLES titles: "No Data", "Programmvorschau",
the channel's name all day) gives no verdict."""
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta

from worldwide_tv_epg.model import Programme

HOURS = 48                          # compared window, from now
STEP = timedelta(minutes=30)
TOLERANCE = timedelta(minutes=20)
SLOT = timedelta(minutes=5)         # same start and same stop within this: the same slot, whatever the titles
                                    # (Eurosport in Dutch and in French, "F1: Rennen" and "Formel 1")
MIN_SAMPLES = 8                     # fewer compared times: no verdict
MIN_TITLES = 3                      # fewer different titles in the window: no real guide, no verdict
ALERT = 0.3                         # agreement under this share: a disagreement
SHIFT_CHECK = 0.6                   # agreement under this share: whole-hour shifts tried (SHIFTS)
SHIFTS = (1, -1, 2, -2)             # hours added to the other feed's times (titles only: no slot agreement)
SHIFT_AGREE = 0.8                   # agreement once shifted over this share: a time offset (the best shift)

_WORD = re.compile(r'[a-z0-9]+')
# titles that say there is no guide: such programmes are not compared
_FILLER = re.compile(r'^\W*(no data|no information|no programme information|channel off ?air|off ?air|sign off'
                     r'|to be announced|tba|programme not available|program not available|this is .+|closedown)\W*$',
                     re.I)


@dataclass(frozen=True)
class Pair:
    channel: str
    chosen: str             # the feed published for the channel
    other: str              # another feed mapped to it
    agree: int              # compared times where the titles agree
    samples: int            # compared times
    shift: int = 0          # on a disagreement: hours to add to the other feed's times for it to agree (0: none)

    @property
    def share(self) -> float:
        return self.agree / self.samples if self.samples else 1.0

    @property
    def disagrees(self) -> bool:
        return self.share < ALERT or self.shift != 0

    def to_dict(self) -> dict:
        return {**asdict(self), 'share': round(self.share, 2)}


def words(title: str) -> frozenset[str]:
    s = unicodedata.normalize('NFKD', title or '').encode('ascii', 'ignore').decode().lower()
    return frozenset(w for w in _WORD.findall(s) if len(w) > 1)


def same_title(a: frozenset[str], b: frozenset[str]) -> bool:
    """One title's words within the other's ("Le 20h" / "Le 20h : édition spéciale"), or half of them shared."""
    if not a or not b:
        return False
    return a <= b or b <= a or len(a & b) >= max(1, len(a | b) // 2)


def same_slot(p: Programme, q: Programme) -> bool:
    """The same distinctive slot: a slot of 30 or 60 minutes on the hour or the half hour is not one (two channels
    showing a programme every hour share all their slots)."""
    if p.stop is None or q.stop is None or abs(p.start - q.start) > SLOT or abs(p.stop - q.stop) > SLOT:
        return False
    return p.start.minute % 30 != 0 or p.stop - p.start not in (timedelta(minutes=30), timedelta(minutes=60))


def window(progs: list[Programme], start: datetime, end: datetime) -> list[Programme]:
    """The programmes (sorted) that may be on air in [start - TOLERANCE, end], fillers left out."""
    a, b = start - TOLERANCE - timedelta(hours=12), end + TOLERANCE
    return [p for p in progs if a <= p.start <= b and not _FILLER.match(p.title or '')]


def on_air(progs: list[Programme], t: datetime) -> Programme | None:
    for i, p in enumerate(progs):
        stop = p.stop or (progs[i + 1].start if i + 1 < len(progs) else None)
        if p.start <= t and stop is not None and t < stop:
            return p
    return None


def around(progs: list[Programme], t: datetime) -> list[Programme]:
    a, b = t - TOLERANCE, t + TOLERANCE
    out = []
    for i, p in enumerate(progs):
        stop = p.stop or (progs[i + 1].start if i + 1 < len(progs) else p.start)
        if p.start <= b and stop > a:
            out.append(p)
    return out


def shifted(progs: list[Programme], hours: int) -> list[Programme]:
    d = timedelta(hours=hours)
    return [replace(p, start=p.start + d, stop=p.stop + d if p.stop else None) for p in progs]


def compare(chosen: list[Programme], other: list[Programme], now: datetime, hours: int = HOURS,
            slots: bool = True) -> tuple[int, int]:
    """(times where the titles agree, times compared): only times where both feeds have a programme. `slots`:
    the same distinctive slot also agrees."""
    agree = samples = 0
    t, end = now, now + timedelta(hours=hours)
    chosen, other = window(chosen, now, end), window(other, now, end)
    if min(len({p.title for p in chosen}), len({p.title for p in other})) < MIN_TITLES:
        return 0, 0
    while t < end:
        p = on_air(chosen, t)
        near = around(other, t) if p else []
        if p and near:
            samples += 1
            w = words(p.title)
            agree += any(same_title(w, words(q.title)) or (slots and same_slot(p, q)) for q in near)
        t += STEP
    return agree, samples


def pair(cid: str, main: str, fid: str, chosen: list[Programme], other: list[Programme], now: datetime,
         hours: int = HOURS) -> Pair | None:
    agree, samples = compare(chosen, other, now, hours)
    if samples < MIN_SAMPLES:
        return None
    out = Pair(cid, main, fid, agree, samples)
    if out.share < SHIFT_CHECK:
        best, shift = SHIFT_AGREE, 0
        for h in SHIFTS:
            a, n = compare(chosen, shifted(other, h), now, hours, slots=False)
            if n >= MIN_SAMPLES and a / n > best:
                best, shift = a / n, h
        if shift:
            return replace(out, shift=shift)
    return out


def check(candidates: dict[str, dict[str, list[Programme]]], chosen: dict[str, str], now: datetime,
          hours: int = HOURS) -> list[Pair]:
    """The chosen feed of every channel given by several feeds, compared with each other feed (pairs with enough
    compared times)."""
    pairs = []
    for cid, feeds in candidates.items():
        main = chosen.get(cid)
        if main is None or len(feeds) < 2:
            continue
        for fid, progs in feeds.items():
            if fid != main and (p := pair(cid, main, fid, feeds[main], progs, now, hours)):
                pairs.append(p)
    return pairs
