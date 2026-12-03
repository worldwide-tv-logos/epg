# Adding a source

A source is data, not code: one TOML file per provider in [`sources/`](../sources). Code is written only for a
new kind of file (a reader) or a new kind of correction, never for one source.

## 1. Declare it

Add a feed to the provider's file, or a new file `sources/<provider>.toml`:

```toml
# What the source is, what it covers, anything special about it (one or two lines).

[provider]
name = "Example EPG"
kind = "xmltv"          # the reader of its files: xmltv (plain, gzip or xz)
rank = 3                # preference between providers when two cover a channel equally well (1 first)
role = "main"           # "fallback": used for a channel only when no main feed gives it
language = "fr"         # default language of titles and descriptions
time_offset = 0         # hours to add to its times, for a source whose times are wrong

[[feed]]
id = "example-fr"       # the source name of its guide aliases in mapping/aliases.csv
url = "https://example.org/epg-fr.xml.gz"
countries = ["fr"]      # where its channels are looked for when matching by name
```

| Setting | Rule |
|---|---|
| `id` | lowercase, unique across all files; never changed once published: it is the source of its guide aliases in `mapping/aliases.csv` (its channels are also mapped by iptv-org ID and by name) |
| `rank` | a provider that is better (longer horizon, more details) gets a smaller rank; feeds of the same rank keep the order of their file names |
| `role` | `fallback` for a copy of another source or a source we only want when the main ones fail (it never replaces a main feed for a channel) |
| `time_offset` | only when the times are measured wrong by a constant offset (compare with another source on the same channels); in `[provider]` for every feed, or in one `[[feed]]` for that feed only |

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
(`sites/<site>/`), run by the workflow before each pass:

```toml
[provider]
name = "beIN SPORTS"
kind = "iptv-org"       # read by the grabber, then as XMLTV
rank = 2

[[feed]]
id = "beinsports-mena"
channels = "grabbers/beinsports-mena.channels.xml"   # always grabbers/<feed id>.channels.xml, no url
countries = ["qa"]
```

The channel list is a copy of the grabber's `<site>.channels.xml`, keeping only the channels that give
programmes and that are worth the time of the pass (one request per channel and per day): channels of the
registry without a guide elsewhere, or of the source's countries. The grabbers write iptv-org IDs with their feed
(`SRF1.ch@SD`): `@SD` and `@HD` map to the channel itself, any other feed only to a registry channel with that
exact ID. Measure it as in step 2 after grabbing it locally (in a clone of iptv-org/epg at the commit of the
workflow, `npm ci`):

```bash
npm run grab --- --channels=<epg>/grabbers/<feed id>.channels.xml --output=<epg>/grabbed/<feed id>.xml --days=3
uv run epg run --cache cache --grabbed grabbed --archive archive --out public
```

Check its times against another source on the same channels: a grabber can be wrong for one region only
(`time_offset`). A newer commit of iptv-org/epg in the workflow is a pull request of its own, measured the same
way.

## A new kind of file

A source that does not give XMLTV needs a reader: a module in `worldwide_tv_epg/sources/` with a function
`parse(raw: bytes, language: str) -> Guide` (`model.py`), registered in `READERS` (`sources/__init__.py`) and
`KINDS` (`sources/config.py`), tested on a small real extract in `tests/fixtures/`.
