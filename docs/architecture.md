# Architecture

worldwide-tv-epg is one of the aggregators of the organisation:

| Repository | Role |
|---|---|
| [database](https://github.com/worldwide-tv-logos/database) | channel registry (the only source of `ch_` IDs) and logos |
| **epg** (this one) | TV guides of the registry channels |
| [website](https://github.com/worldwide-tv-logos/website) | website and API, on Cloudflare Workers: https://worldwide-tv.dev |

`database` holds the channels (IDs, names, countries, logos); this repository holds the guide sources **and their mapping to the channels**, and reads only `channels.json` of `database`. The only link between the two is the channel ID `ch_…`: the guides are published by it, and the mapping in `mapping.json` (below).

## One pass (every 6 hours, `.github/workflows/run.yml`)

1. **Collect**: every feed of `sources/` (one folder per country, the providers in `sources/providers.toml`, see
   [adding-a-source.md](adding-a-source.md)), one after the other with a pause, a busy site or a cut response tried
   again. A website without an XMLTV file (kind `iptv-org`) is read first by the iptv-org/epg grabber (`epg grab
   --all`), pinned to the tested commit of `sources/providers.toml`, with the channel list next to its feed
   (`sources/<country>/<feed id>.channels.xml`); its XMLTV file is then read like a download. Each feed is read by the reader of
   its kind, with the corrections declared for its provider (time offset). A feed that fails is skipped and
   reported; its channels keep their archived programmes.
2. **Normalise** every feed the same way (`pipeline/normalize.py`; times are already in UTC, converted by the
   readers): programmes whose title says the source has no guide ("No Data", "No Event Today", listed in
   `rules/normalize.toml`, any language) are removed, and so are programmes without a title or a duration; of two
   programmes starting at the same time the longest is kept; a programme running past the next one's start ends
   there. Off-air programmes ("Sendepause", "Fin des programmes", also in `rules/normalize.toml`) are kept but
   cover no hours when a feed is chosen. A description that says nothing (`no_desc`: "Aucune description", a
   link to the source's help page) is removed, the programme kept; a programme whose title is only the channel's
   name, with nothing else to say, is a placeholder and is removed (`name_only`). What was changed is counted per feed in `status.json` (`normalised`).
3. **Map** each guide channel to a registry channel (`pipeline/mapping.py`): its alias in `mapping/aliases.csv`
   (source, guide ID, channel: set by review or proven by the programmes; `none` for a guide channel that must map
   to nothing, a filler or another channel than its ID says), else its guide ID when it is one of the
   iptv-org IDs of a registry channel (`iptv_ids` of `channels.json`), else a name unique among the registry
   channels of the source's countries: the main name first (quality marks kept: "Cinemax West" and "Cinemax West
   HD" are two channels), then word by word without quality marks or a final "TV" ("Bloomberg TV" / "Bloomberg"),
   then another name. A name shared by several channels maps to nothing, and a timeshift ("TF1 +1") is never its
   channel: nothing is guessed. Every guide channel of every feed, mapped (with how) or not, is published in
   `mapping.json`; a missing or wrong mapping is fixed by an alias here.
4. **Archives**: the guides already published for the window are downloaded from the daily releases (the sources
   do not give the past days back).
5. **Merge**, per channel: a main feed before a fallback one, then the feed covering the most hours of the next
   7 days (off-air programmes cover none); ties go to the first feed (by provider rank). For each day, a channel's fresh programmes replace its archived ones; a channel missing from
   today's sources keeps its archived programmes (last good version).
   **Derived guides** (`pipeline/derive.py`) then fill the channels that no feed gives for the coming days:
   - a timeshift channel of the registry (`timeshift = N`, "TF1 +1") gets the guide of its `parent`, N hours later;
   - a channel listed in `mapping/inherit.csv` gets the guide of another channel: as is (`same`, a simulcast) or
     marked `approx` on each programme (a close schedule only, such as a regional edition with no guide of its own).
   A channel's own guide always wins. Derivation runs on the whole window, so a timeshift gets its parent's late
   evening of the previous day; a derived guide can come from another derived one; a loop or a rule toward an
   unknown channel derives nothing and is reported (`status.json` `derived`, the check report). When a channel has
   its own guide and a derivation rule, the derived guide is compared with it like another feed (consistency, below):
   a wrong `timeshift` shows as a disagreement.
6. **Publish** from 7 days ago to 7 days ahead, one XMLTV guide and one JSON guide per country and per UTC day
   (`<cc>/<YYYY-MM-DD>.xml.gz`, `<cc>/<YYYY-MM-DD>.json`), `index.json`, `status.json`; **check** (channels with
   programmes today, today's file of each country, published size under the alert threshold, below the 10 GB of
   the free plan of Cloudflare R2, shared with database), and the **consistency** of the feeds: see below.
7. **Release** each day (tag `<YYYY-MM-DD>`, `<cc>.xml.gz` and `<cc>.json.gz`): only the country guides that
   changed are uploaded; releases older than 30 days are deleted. Then **publish** to Cloudflare R2 (`.github/scripts/r2.sh`).

## Consistency of the feeds (`pipeline/consistency.py`)

When several feeds map to one channel, the chosen feed is compared with each other one over the next 48 hours:
every 30 minutes, the title on air in the chosen feed is looked for among the other feed's titles around that time
(20 minutes either way; words of one title within the other's, or half of them shared). The same distinctive slot
(same start and stop, not a 30 or 60 minute slot on the hour or half hour) also agrees, as titles differ between
languages. Off-air programmes are not compared; a feed with fewer than 3 different titles in the window (the
channel's name all day) gives no verdict. A pair is a **disagreement** when:

- under 60 % agreement, its titles agree (over 80 %) once the other feed's times are moved by 1 or 2 hours: a
  time offset in one of the two feeds;
- otherwise, under 30 % agreement: one of the two feeds is mapped to another channel (a wrong guide alias in the
  registry) or gives another edition (UHD, another country's).

Disagreements are listed in `status.json` (`consistency`) and in the summary of `epg check`. They never fail a
pass: the fix is an alias in `mapping/aliases.csv` or a correction in `sources/`.

## Daily review by Claude (`review.py`, `.github/workflows/review.yml`)

Each pass also writes the cases to review (`review/review.json`, an artifact of the run, never published):

- the **failed** feeds (download refused, file moved, grabber failed);
- the feeds with a suspected **time offset**: a whole number of hours apart from the other feeds on most of the
  channels they share, and shifted against more feeds than the feeds they are shifted against;
- the **disagreements** above, with the title on air in each feed every hour;
- the **dead aliases** (to a channel no longer active);
- the **unmapped** guide channels with a real guide (three titles at least in the coming 48 hours), with the registry
  channels of similar names in the feed's countries (the candidates, maybe none);
- the guide channels with a real guide that stand for a channel the registry says is **closed** (by a dead alias,
  an iptv-org ID or the main name): published in `mapping.json` (`closed` of each feed), where `database` checks the
  channel's status.

A disagreement or a feed shift becomes a case only once the last three passes (about 12 hours) all saw it
(`review.persistent`, `epg review --previous`): a feed that lags, carries a filler or is shifted for a few hours is
not wrong for good.

Every decision of the review is tied to a case (`ledger.py`): `epg review` also writes `cases.json` (each case, the
guide channels and feeds it is about, the names a proof page should show); with the gate of the workflow open
(`temp/gate/kind`) every command needs `--case` and `--reason`, is refused outside what the case allows, and appends
to `temp/decisions.jsonl`, with its class (A adds or repairs, B takes something away and needs `--proof <url>`). A
hook (`.claude/hooks/gate.py`) refuses Claude's final answer while a case has no decision (`epg pending`) and any
hand edit of the mapping, the ledger or `.claude/`. Then `epg gate` (`gate.py`, run by `review.sh`) decides what is
merged: each class B proof page is read (it must answer, not be a feed of the case, and name the channel:
`proofs.py`), a decision whose proof fails and any change the ledger does not explain are put back as on main, and
more than 10 class B decisions hold everything (label `needs-human`). The pull request's report is made from the
ledger, Claude's notes after it. `review.yml` started by hand with `dry_run` does all this and only writes the report.

Once a day, `review.yml` gives Claude the day's share (`epg review`: every failed feed, offset and dead alias, 30
disagreements and 80 unmapped channels at most, the target countries first, cases dismissed less than 90 days ago
and channels already reported missing left out). Claude checks them on the web and settles each one (CLAUDE.md):
`epg alias` / `unalias` (`mapping/aliases.csv`), `epg offset` (`time_offset` of a feed), `epg title`
(`rules/normalize.toml`), a fix of a feed's address (`sources/`), `epg missing` (a real channel not in the registry:
`mapping/missing.csv`, published in `missing.json` while its guide channel maps to nothing, where `database` adds
it) or `epg dismiss` (`mapping/reviewed.csv`). The change is merged when Claude says ready, the tests pass and the
check.yml passes on its branch (started by the review: a pull request of the workflow starts no workflow); the next pass uses it. Nobody reviews after Claude.

## Running on time and watching (`clock.yml`, `health.yml`, `claude.yml`)

GitHub delays or drops scheduled runs when it is busy (one or two passes a day were measured instead of four). The
`clock` workflow (`.github/scripts/clock.py`, `.github/clock.json`) starts every workflow that did not start since its
last slot (a pass as soon as the last publication is 5.5 hours old, checked every hour; the review at 02:50; the health check at 08:30) by `workflow_dispatch`, which is not
dropped, then waits until the next slot and starts itself again; one clock at a time, its hourly schedule restarts
the chain if it broke, and each workflow keeps a schedule as a fallback. A start by the clock or the schedule runs a
pass only when the last publication (`generated` of `status.json`) is 5.5 hours old; a start by hand always runs one.
`health.yml` lists every day what went wrong (a workflow failed, guides not published for 8 hours, a feed failed, a
pull request of the bot left open) and has Claude fix it in the same run; one issue labelled `health` keeps what it
did. `claude.yml`: a maintainer writes `@claude` in an issue or a pull request.

`.claude/` holds what the unattended Claude runs load with claude-code-action (it reads the project settings):
skills, subagents, and hooks (`.claude/settings.json`, `.claude/hooks/gate.py`). The hooks do nothing unless the
workflow opened a gate (`temp/gate/kind`, written before Claude starts), so `@claude` and local sessions are never
held. On a pull request the action takes `.claude/` from the base branch: a change there only works once merged.
A run with a structured output (`--json-schema`) ends as soon as Claude gives it, whatever a Stop hook says (measured
on a runner): such a run is kept working by a PreToolUse hook that refuses the `StructuredOutput` tool; a Stop hook
only holds runs without one. `agent_smoke.yml`, started by hand, checks on a runner that a skill, a subagent, both
hooks and a structured output all work, before a review relies on them.

## Code

| Module | Role |
|---|---|
| `model.py` | `Programme`, `Guide`: the internal format, the same for every source |
| `net.py` | downloads: sequential with a pause, retries, size limit, cache folder for replays |
| `sources/config.py` | `sources/providers.toml` and the feed files of the country folders, checked; the grabbers' commit |
| `sources/xmltv.py` | reader of XMLTV files (plain, gzip, xz) |
| `sources/fixes.py` | corrections declared for a provider (time offset) |
| `sources/__init__.py` | readers by kind (`READERS`), `read(feed, raw)` |
| `pipeline/normalize.py` | the same normalisation of every feed (titles without a guide, duplicates, overlaps) |
| `mapping/aliases.csv` | guide aliases: source, guide ID, channel ID (or `none`) |
| `mapping/reviewed.csv` | cases of the daily review dismissed (nothing to change, or not provable), with the reason |
| `pipeline/mapping.py` | channels and guide IDs of the registry, mapping of a guide channel |
| `pipeline/merge.py` | one guide per channel, channels mapped and chosen per feed, every feed of a channel |
| `pipeline/consistency.py` | feeds that disagree on a channel (wrong mapping, other edition, time offset) |
| `pipeline/window.py` | window of days, past days read back from the daily releases |
| `pipeline/derive.py` | derived guides: timeshifts of the registry, inherited guides (`mapping/inherit.csv`) |
| `mapping/inherit.csv` | inherited guides: channel, from (the channel giving the guide), kind (`same`, `approx`), note |
| `publish/xmltv.py`, `publish/guide_json.py` | writers of a guide |
| `publish/files.py` | guides per country and per day (site and releases), `index.json` |
| `checks.py` | checks of a published folder, report of the disagreements |
| `review.py` | cases of the daily review by Claude, the day's share, dismissed cases |
| `ledger.py` | the day's cases (`cases.json`) and the decisions of the reviewer (`temp/decisions.jsonl`), checked with a gate open |
| `gate.py`, `proofs.py` | what of the review is merged: proof pages read, changes without a decision put back, circuit breaker, report |
| `cli.py` | `epg sources` (`--country`), `epg grab` (the iptv-org grabbers), `epg run`, `epg check`; the reviewer's commands `epg review`, `find`, `alias`, `unalias`, `offset`, `missing`, `dismiss`, `title`, `settle`, `pending`, `gate` |

Tests follow the same split (`tests/test_<module>.py`); `tests/fixtures/` holds a small real extract of each
provider's file.
