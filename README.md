# worldwide-tv-epg

TV guides (EPG) aggregated from public XMLTV sources and channel websites, published under the channel IDs of
[worldwide-tv-logos](https://github.com/worldwide-tv-logos/database): one ID per channel gives both its logo and
its guide.

Updated every 6 hours, from 7 days ago to 7 days ahead. Browse the guide of each channel on the
[website](https://worldwide-tv.dev) (search a channel, open its page; the page of a country links its files for every day).

## Files

One XMLTV guide and one JSON guide per country and per UTC day, with the same content.

| File | Content |
|---|---|
| `<country>/<YYYY-MM-DD>.xml.gz` | XMLTV guide of a country for one day (e.g. `fr/2026-11-25.xml.gz`), for IPTV players |
| `<country>/<YYYY-MM-DD>.json` | the same guide in JSON, for applications |
| `index.json` | countries, days and channels published, and the source chosen for each channel (`derived` for a derived guide, with where it comes from) |
| `mapping.json` | every guide channel of every source: the registry channel it maps to and how (alias, iptv-org ID, name), or nothing; `closed`: guide channels with a real guide that stand for a channel the registry says is closed |
| `missing.json` | channels that a guide gives and that are not in the registry yet (checked by Claude), for `database` to add; `parent` and `timeshift` for an edition or a timeshift ("TF1 +1") |
| `status.json` | state of each source at the last run (what its normalisation changed), feeds that disagree on a channel (`consistency`) |

Base URL: `https://cdn.worldwide-tv.dev/epg/`, from 7 days ago to 7 days
ahead. The [releases](https://github.com/worldwide-tv-logos/epg/releases) keep 30 days: one release per day
(`2026-11-25`), with `<country>.xml.gz` and `<country>.json.gz`.

```json
{"country": "fr", "date": "2026-11-25", "channels": [
  {"id": "ch_ccg64xsq5h", "name": "TF1", "logo": "https://cdn.worldwide-tv.dev/database/logos/ch_ccg64xsq5h.png",
   "programmes": [
     {"start": "2026-11-25T19:00:00Z", "stop": "2026-11-25T19:45:00Z", "title": "Le journal", "categories": ["News"]}
   ]}
]}
```

A programme gives everything its source gives; a field the source does not give is left out:

| Field | Content |
|---|---|
| `start`, `stop` | UTC times (`stop` missing when the source gives none) |
| `title`, `subtitle`, `desc` | title, episode title, description (in the language of the source) |
| `categories`, `keywords` | genres, keywords |
| `episode`, `episode_ns` | episode as shown (`S2 E5`), and its XMLTV numbering when given (`1.4.`, from 0) |
| `icon`, `images` | main image, other images (posters, backdrops) |
| `credits` | people by role: `director`, `actor`, `writer`, `adapter`, `producer`, `composer`, `editor`, `presenter`, `commentator`, `guest` (an actor's role in brackets: `Dave Bautista (Max)`) |
| `date`, `countries` | year of production, countries of production |
| `ratings`, `star_ratings` | age ratings and marks, `{"system": "CSA", "value": "-10"}` |
| `review`, `quality` | a short review, the video quality (`HD`) |
| `new`, `live`, `premiere`, `previously_shown` | `true` when the source says so |
| `approx` | `true` on an inherited guide whose schedule is only close (see below) |

A channel can have a **derived guide** when no source gives it (`derived` next to its `id`):
`{"from": "ch_…", "timeshift": 1}` for a timeshift channel ("TF1 +1": its main channel's guide, an hour later),
`{"from": "ch_…", "kind": "same"}` or `"approx"` for a guide inherited from another channel
([mapping/inherit.csv](mapping/inherit.csv)). A source giving the channel itself always wins.

The XMLTV files give the same fields with their XMLTV elements.

A day is a UTC day: a programme belongs to the day it starts. Times are UTC (ISO 8601). The channel IDs are those
of worldwide-tv-logos (`channels.json`): one ID gives both the logo and the guide.

## How it works

See [docs/architecture.md](docs/architecture.md). In short: every feed declared in [sources/](sources) (one folder
per country) is downloaded and normalised the same way (placeholder titles such as "No Data" removed, duplicates
and overlaps fixed: [rules/normalize.toml](rules/normalize.toml)), each guide channel is mapped to a registry channel (by its alias in
[mapping/aliases.csv](mapping/aliases.csv), else by its iptv-org ID, else by a name unique in the source's
countries), the feed covering the most of the coming days wins
for each channel, a channel no feed gives gets a derived guide when it can (a timeshift, an inherited guide), and the result is published on Cloudflare R2 (https://cdn.worldwide-tv.dev/epg/) and in the daily releases, which also give back the
past days. To add a source: [docs/adding-a-source.md](docs/adding-a-source.md).

## Development

```bash
uv sync
uv run pytest -q
uv run ruff check .
uv run epg sources                                            # feeds, in the order they are used
uv run epg run --cache cache --archive archive --out public   # a real pass; downloads saved in cache/
uv run epg run --cache cache --archive archive --out public   # again: replayed on the same files, no download
uv run epg check --out public
```
