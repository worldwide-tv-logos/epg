# Adding a source

A source is data, not code, in [`sources/`](../sources). Code is written only for a new kind of file (a reader)
or a new kind of correction, never for one source.

```
sources/
  providers.toml                 every provider (how it is read and preferred), the commit of the grabbers
  fr/                            one folder per country: everything that feeds it
    iptv-epg.toml                the feeds of a provider for this country
    beinsports.toml
    beinsports-fr.channels.xml   the channel list of a feed read by an iptv-org grabber
  ch/ ...
```

A feed lives in the folder of its first country; a feed covering several countries goes in its main one (xmltvfr,
for France, Belgium, Switzerland and Canada, is in `fr/`). `uv run epg sources --country es` lists every feed that
covers a country, wherever it lives.

## 1. Declare it

A new provider gets a table in `sources/providers.toml`:

```toml
# What the source is, what it covers, anything special about it (one or two lines).
[provider.example]
name = "Example EPG"
kind = "xmltv"          # the reader of its files: xmltv (plain, gzip or xz), or iptv-org (below)
rank = 3                # preference between providers when two cover a channel equally well (1 first)
role = "main"           # "fallback": used for a channel only when no main feed gives it
language = "fr"         # default language of titles and descriptions
time_offset = 0         # hours to add to its times, for a source whose times are wrong
```

and its feeds go in `sources/<country>/<provider key>.toml` (here `sources/fr/example.toml`):

```toml
# Example EPG (sources/providers.toml)

[[feed]]
id = "example-fr"       # the source name of its guide aliases in mapping/aliases.csv
url = "https://example.org/epg-fr.xml.gz"
countries = ["fr"]      # where its channels are looked for when matching by name; the first is the folder
```

| Setting | Rule |
|---|---|
| `id` | lowercase, unique across all files; never changed once published: it is the source of its guide aliases in `mapping/aliases.csv` (its channels are also mapped by iptv-org ID and by name) |
| `rank` | a provider that is better (longer horizon, more details) gets a smaller rank; feeds of the same rank are taken by provider key, then country folder, then their order in the file |
| `role` | `fallback` for a copy of another source or a source we only want when the main ones fail (it never replaces a main feed for a channel) |
| `time_offset` | only when the times are measured wrong by a constant offset (compare with another source on the same channels); in `[provider]` for every feed, or in one `[[feed]]` for that feed only |
| `min_channels` | in a `[[feed]]`: the fewest channels a pass must read. A feed under it is reported as failed in `status.json` (its programmes are still used), so the health check and the daily review see it. Without it: at least one channel, and for a grabbed feed half of its channel list. Set it for a list holding event channels (programmes on match days only) |

## 2. Measure it

```bash
uv run epg sources                                             # the file is valid, the feed is listed
uv run epg run --cache cache --archive archive --out public    # one real pass, every download saved in cache/
uv run epg check --out public                                  # state of each feed: read, mapped, chosen
```

`--cache` saves every downloaded file: run the pass again with the same `--cache` folder to replay it without
downloading anything (to compare two versions of the code or of the sources, file by file).

In `public/status.json`, the new feed gives its channels read, mapped (to registry channels) and chosen (the best
guide of a channel). A feed that maps few channels needs guide aliases in `database`: mapping is never fixed here.

## 3. Pull request

The description gives the source, what it covers and the measure: channels read, mapped and chosen, and the
countries whose number of channels with a guide changes. Tests and ruff green.

## A website read by an iptv-org grabber

A site without an XMLTV file can be read by one of the grabbers of [iptv-org/epg](https://github.com/iptv-org/epg)
(`sites/<site>/`), run by the workflow before each pass (`epg grab --all`), at the commit of `[grabber]` in
`sources/providers.toml`:

```toml
# sources/providers.toml
[provider.beinsports]
name = "beIN SPORTS"
kind = "iptv-org"       # read by the grabber, then as XMLTV
rank = 2

# sources/qa/beinsports.toml: no url, the channel list is sources/qa/beinsports-mena.channels.xml
[[feed]]
id = "beinsports-mena"
countries = ["qa"]
```

The channel list is a copy of the grabber's `<site>.channels.xml`, keeping only the channels that give
programmes and that are worth the time of the pass (one request per channel and per day): channels of the
registry without a guide elsewhere, or of the source's countries. The grabbers write iptv-org IDs with their feed
(`SRF1.ch@SD`): `@SD` and `@HD` map to the channel itself, any other feed only to a registry channel with that
exact ID. Grab it locally (Node.js 22; the grabbers are cloned in `grabber/` at the pinned commit the first
time), then measure it as in step 2:

How the websites are read is data too: `days`, `max_connections` and `timeout` (seconds) in `[grabber]` for every
grabbed provider, and in a provider's table for a website that needs others (slow, or refusing many requests at
once: `max_connections = 1`). A website that answers 503 past some requests a minute also needs a longer `delay`
(seconds between two requests, instead of the grabber's site config; optional, a provider's table only).

```bash
uv run epg grab beinsports-mena            # -> grabbed/beinsports-mena.xml
uv run epg run --cache cache --grabbed grabbed --archive archive --out public
```

Check its times against another source on the same channels: a grabber can be wrong for one region only
(`time_offset`). A newer commit of iptv-org/epg (`[grabber]` in `sources/providers.toml`) is a pull request of
its own, measured the same way.

## A new kind of file

A source that does not give XMLTV needs a reader: a module in `worldwide_tv_epg/sources/` with a function
`parse(raw: bytes, language: str) -> Guide` (`model.py`), registered in `READERS` (`sources/__init__.py`) and
`KINDS` (`sources/config.py`), tested on a small real extract in `tests/fixtures/`.
