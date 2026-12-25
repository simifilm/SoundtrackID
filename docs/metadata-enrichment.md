# Metadata Enrichment

The metadata enrichment feature adds **film** and **composer** context to an
analysis run. Its main purpose is to support **public-domain (PD)
copyright analysis** of identified music: in CH/EU, music enters the public
domain 70 years after the **composer's** death.

It runs in two places:

- **Film** — before the analysis starts, in the **Confirm the films or series**
  table, a row per film. The fields are pre-filled from the video file's MP4
  tags, the title from the file's name where they have none (without its
  extension, each `_` a space); **Look up online** lists the films and series
  they may mean, and the one the user chooses replaces the row's fields. The
  confirmed film is passed to `/analyze` (each film of a batch to `/batches`),
  so the film year is known while matches are ranked.
- **Composer** — automatically at the end of `/analyze` (and of `/resume`), once
  for every identified song.

---

## What gets enriched

### Film block (`results.film`)

```json
{
  "title": "Sunset Boulevard",
  "year": 1950,
  "director": "Billy Wilder",
  "director_death_year": 2002,
  "imdb_id": "tt0043014",
  "tmdb_id": 599,
  "media_type": "movie",
  "sources": ["tmdb"]
}
```

`media_type` is TMDb's: `"movie"` for a film, `"tv"` for a series. It tells
which the TMDb ID is, as a film and a series can have the same one. A series'
`director` is every director of its episodes, most episodes first
(`"Michelle MacLaren, Adam Bernstein, …"`), and it has no `director_death_year`.

Rendered as a purple header above the results table, each director linked. The
director's death year is not shown: the operative PD date is the composer's
death year, not the director's.

### Per-cue enrichment (`cue.enrichment`)

```json
{
  "composer": "Freddie Mercury",
  "composer_birth_year": 1946,
  "composer_death_year": 1991,
  "work_title": "Bohemian Rhapsody",
  "work_url": "https://musicbrainz.org/work/…",
  "iswcs": ["T-…"],
  "original_year": 1975,
  "composer_match": "isrc",
  "authors": [
    {
      "name": "Freddie Mercury",
      "roles": ["composer", "lyricist"],
      "birth_year": 1946,
      "death_year": 1991,
      "wikidata_url": null
    }
  ],
  "latest_author_death_year": 1991,
  "authors_complete": true,
  "authors_partial": false,
  "public_domain": false,
  "pd_presumption": null,
  "sources": ["musicbrainz", "wikidata"]
}
```

- `work_url` — the work's page on MusicBrainz (or on Wikidata, when the
  Wikidata search found it): which work it is. Cues whose lookups found the same
  work are one work in the Works view, also covers and recordings under another
  title (see [Works](#works)).
- `iswcs` — the work's ISWCs from MusicBrainz, the codes its collecting
  societies register it under; sometimes more than one, as a work may be
  registered twice.
- `isrc_wikidata` — the Wikidata page of the recording with each of the song's
  ISRCs (P1243), by ISRC, for those Wikidata has: few, as Wikidata holds tens of
  thousands of ISRCs. Present also when nothing else was found; absent when no
  ISRC is on Wikidata. The work's details link each recording's ISRC there.
- `authors` — every composer, lyricist and writer of the work, with their life
  years. Performers are left out: their related right is shorter than the
  70-year term on the authors.
- `public_domain` — `true` only when every author died more than 70 years ago
  and the author list is complete; `false` as soon as one known author died
  within 70 years; `null` when neither can be said.
- `pd_presumption` — for authors without a death year: `true` when the youngest
  of them was born more than 170 years ago (100-year lifespan + 70 years).
- Both verdicts, with `latest_author_death_year` and `authors_complete`, change
  with the year (a work whose last author died in 1956 is in the public domain
  from 2027), so they are assessed again from `authors` whenever a run is read;
  a `results.json` holds them as of its last save.
- `authors_partial` — the author list may be incomplete (the Wikidata search
  only finds the composer).
- `original_year` — the work's first publication year (Wikidata), used to flag
  music that postdates the film: the cue's `anachronistic`, in the results and
  the CSV, worked out (with the cue's `track_key`, which work it is) whenever a
  run is read or saved, also after a hand edit.

A lookup that finds nothing gives the song's cues `{"not_found": true}`;
`enrichment: null` is a cue never looked up, as in a run from before the
lookup. A lookup that fails is not the same as finding nothing: the song's cues
get `{"lookup_error": "MusicBrainz is busy (HTTP 503), also after 3 retries.
Look it up again later. This doesn't mean MusicBrainz lacks the song.",
"retry": true}` instead, which says which service failed, how, and whether
looking it up again can help: `retry` is false when the service refused the
request (see [Errors](#errors)).

In the Works view this fills the **Title** column (`work_title`, else the
shortest title its recordings were identified by, in grey italics), the
**Composer** column (with `+N` when the work has co-authors, *Not found*, or
or *Lookup failed*),
the **Date** column (`original_year`, else the provider's release year in grey)
and the **Rights** column: *Public domain*, *Protected* or *Unverified*, which
opens the work's details: why its lookup failed (with **Retry** where looking
it up again can help), its page and ISWCs, the authors
and a one-sentence explanation, and its recordings when it has several or one
with an ISRC.

`composer_match` distinguishes confidence; a tooltip on the grey italics says how the
composer was found, and how confident that is:

| Value | Confidence | Provenance | UI |
|---|---|---|---|
| `"isrc"` | High | MusicBrainz ISRC chain | Normal styling |
| `"recording"` | Medium | MusicBrainz recording found by title and performer | Grey italics |
| `"work"` | Medium | MusicBrainz work found by title, matched against the artist | Grey italics |
| `"search"` | Low | Wikidata title+artist search | Grey italics |
| `null` | None | No source had a hit, or the composer was edited by hand | Empty cell, or the edited composer in normal styling |

---

## Data flow

```
                   ┌───────────────────────────────────────────────────────┐
   Upload          │  POST /identify → stage the upload, read MP4 tags     │
                   │  via mutagen (Subler-compatible):                     │
                   │    • ©nam → title    ©day → year                      │
                   │    • iTunMOVI plist → director                        │
                   │    • ----:com.apple.iTunes: → IMDb/TMDb IDs           │
                   │  No title in them → from the file's name              │
                   └───────────────────────────┬───────────────────────────┘
                                               ▼
                   ┌───────────────────────────────────────────────────────┐
   Confirm film    │  Row pre-filled with these; the user edits it         │
                   │  "Look up online" → POST /film/search → the user      │
                   │    chooses a film or series → POST /film/lookup by    │
                   │    its TMDb ID and media type (TMDb → Wikidata),      │
                   │    which replaces the fields                          │
                   └───────────────────────────┬───────────────────────────┘
                                               ▼
                   ┌───────────────────────────────────────────────────────┐
   Analyze         │  POST /analyze {staging_id, film} → analysis.analyze  │
                   │    ├─ pipeline.run(...) → cues; results.film = film   │
                   │    ├─ temporal re-rank using the film year            │
                   │    └─ composer lookup for every song                  │
                   │       (SSE step "enriching", detail "i/total")        │
                   │                                                       │
                   │  results.json written once, when the run is complete  │
                   └───────────────────────────────────────────────────────┘
```

The CLI (`soundtrackid analyze`) runs the same analysis. Its
`--title`, `--year` and `--imdb-id` options (for one film) and `--lookup-film`
(for each film of a batch too) take the place of the Confirm the films or series
table.

---

## Lookup chains

### Film: TMDb → Wikidata

| Source | Role | Why |
|---|---|---|
| **TMDb** | Primary | Best coverage; reliable API; auth via v4 Bearer header (no key leakage into proxy logs) |
| **Wikidata** | Strong secondary | Free, open SPARQL; good director death-year data via `wdt:P570` |

Merge rule: first non-null value wins per field. The `sources` list records
which API supplied which data. The IMDb and TMDb IDs given come last, kept only
where no source found the film's own: a given ID can be wrong.

TMDb chain for a film or series:
1. `/3/movie/{tmdb_id}`, or `/3/tv/{tmdb_id}` with `media_type: "tv"` (by TMDb
   ID), else `/3/find/{imdb_id}` (by IMDb ID: its film, else its series), else
   the first match of `/3/search/movie?query=...`, else of `/3/search/tv` (by
   title): each tried when the one before finds nothing. The CLI, where no one
   chooses, thus takes a film over a series of the same title, unless the year
   rules it out.
2. A film: `/3/movie/{tmdb_id}/credits`; if director found but no death year:
   `/3/person/{director_id}` for `deathday`
3. A series: `/3/tv/{tmdb_id}/external_ids` for its IMDb ID, and
   `/3/tv/{tmdb_id}/aggregate_credits`, the crew of all its episodes, for its
   directors and composers, most episodes first. With a title and a year a
   series is complete: Wikidata is not asked, as it would add one of its
   directors as the director.

The films and series to choose from (`FilmLookup.search`): those the TMDb and
IMDb IDs point to (a TMDb ID as both a film's and a series'), then up to 10
title matches, films and series alternately, searched again without the year
when none match with it. A series matches the year of any of its episodes. When
TMDb has none (no key, no match, unreachable), the one film Wikidata finds.

### Composer: MusicBrainz → Wikidata

| Source | Role | When |
|---|---|---|
| **MusicBrainz (ISRC chain)** | Primary, high confidence | The cue has an ISRC; tagged `composer_match: "isrc"` |
| **MusicBrainz (recording by title and performer)** | Fallback, medium confidence | The song has no ISRC, or one that leads to no authors (a compilation's or reissue's is often missing from MusicBrainz, or its recording is linked to no work). Also finds covers, whose performer isn't an author; tagged `"recording"` |
| **MusicBrainz (work by title)** | Fallback, medium confidence | The recording isn't found either (common for reissues missing from MusicBrainz). Searches works by the cue's title and keeps the one whose authors best match the identified artist (up to 4 candidates; at least one name must match); tagged `"work"` |
| **Wikidata (title+artist search)** | Last resort, low confidence | All MusicBrainz routes miss. Finds only the composer, so the author list is flagged partial; tagged `"search"` |
| **Wikidata (P434 cross-ref)** | Life-year top-up | MusicBrainz lacks an author's birth or death year — looked up by **MusicBrainz artist ID** via Wikidata's P434 property, *not* by name (avoids name collisions like multiple "Hans Zimmer"). Not for bands: their dates are founding and break-up |
| **Wikidata (work date)** | `original_year` | Earliest publication or inception date of a work with this title by the composer or the identified artist |
| **Wikidata (ISRC)** | `isrc_wikidata` | The items with one of the song's ISRCs (P1243): each recording's page, one query per song |

A song is looked up by the first ISRC its cues have, if any, and the result
holds for all its cues.

MusicBrainz ISRC chain:
1. `GET /ws/2/isrc/{isrc}` → recordings (note: no `inc` param — recordings nest directly)
2. `GET /ws/2/recording/{rec_id}?inc=work-rels` → linked work
3. `GET /ws/2/work/{work_id}?inc=artist-rels` → author relations (composer, lyricist, writer) → artist MBIDs + work title
4. `GET /ws/2/artist/{artist_id}?inc=url-rels` → `life-span` and the Wikidata link, per author

MusicBrainz recording search:
1. `GET /ws/2/recording?query=recording:"{title}" AND artist:"{performer}"` →
   up to 100 recordings, the title without version tag and the performer the
   first of the artists the provider credits. Kept are those with the same title
   and performer, whatever their case, accents, punctuation and version tag
2. `GET /ws/2/recording/{rec_id}?inc=work-rels` → linked work, for up to 5 of
   them, those on the most releases first: they are the best kept. Many
   recordings are linked to no work, and some to a wrong one, so the work most
   of them are of is taken, as soon as two agree
3. The work and its authors, as steps 3 and 4 above

MusicBrainz is rate-limited to **1 req/sec** with a polite User-Agent header.
Each lookup instance waits out the second since its last call; cache hits skip
the wait.

### Errors

A request to MusicBrainz or Wikidata that gets no answer, a busy answer (503,
429) or a server error (500, 502, 504) is asked again after 2, 5 and 10 s, or
as long as the service asks to wait (`Retry-After`, up to 60 s); each retry is
logged. When it still fails, or for any other error (such as 400), the lookup of
that song stops with `LookupFailed`: its cues get `lookup_error`, a warning is
logged, and the other songs are looked up on. It doesn't fall back to the
recording or work by title, which would hide the failure behind a less certain
match. A 404 is not an error: the service doesn't know the ISRC or entry.
MusicBrainz's busy answer (503) comes from its rate limiter before the request
is handled, so it is the same whether it has the entry or not. An ISRC is asked
for uppercase, without hyphens or spaces; one that isn't an ISRC isn't asked
for, as MusicBrainz would refuse it (400): the song is looked up by its title
and artist instead.

**Retry** (`POST /results/{run}/lookups` with the work's `segment_ids`) looks
up again the songs of one work whose lookup failed, as a later try may find
them, but not those given a composer by hand since. It is shown unless
`retry` is false: a refused request would be refused again. The other works
keep theirs. Lookups run one at a time, so that several retries don't ask
MusicBrainz more than once a second.

### Works

Which work a cue is (`track_key`, `derived.py`) is worked out in two steps:

1. **Songs.** Cues are one song when they share an ISRC (one recording, which
   the providers may title or credit differently), or their artist and their
   title without a version tag: "(Album Version)", "(Extended)", "[Live]",
   "- Remastered 2011", "(Mono)" and the like. Other additions to a title stay,
   as they tell songs apart: "Main Title (From 'Star Wars')" isn't "Main Title
   (From 'Superman')". Each song is looked up once.
2. **Works.** Songs whose lookups found the same work (`work_url`) are one
   work: covers by other artists, and recordings under another title. A song
   without a work found is its own entry.

A hand edit of a recording's title keeps the work found for it; choosing
another song for a segment (Timeline → Alternatives) looks it up again.

### Intra-run caching

`MusicLookup` keeps per-instance dicts that survive one run's composer lookup:

- `isrc → recording`
- `recording_id / work_id → work`
- `artist_id → artist`
- `artist MBID → (birth, death)` from Wikidata
- `(title, names) → original_year`

The enricher also looks up each song only once (see [Works](#works)): its cues
share one result.

A film with 30 cues built around 5 unique composers issues roughly **20 API
calls instead of ~150**.

---

## TMDb credentials (`.env`)

```bash
FIWI_TMDB_API_TOKEN=eyJhbGc...      # v4 Bearer JWT (preferred — header auth)
FIWI_TMDB_KEY=xxxxxxxxxxxxxx         # v3 hex (fallback — query param)
```

Loaded by `python-dotenv` at server startup. `.env` is gitignored. It holds
these two keys and nothing else: the PyInstaller spec bundles it into the app as
it is, so production builds pick up the same credentials, and stops the build if
it holds any other key. A developer's own keys go in `.env.dev`, which is never
bundled (see the README's "Environment files").

The keys can also be entered in the app under **Settings → API keys**. They are
saved in `settings.json` next to the cache folder and override the `.env`
values.

When the Bearer token is present, the v3 query param is never used — keys do
not leak into HTTP access logs or proxy traces.

If neither credential is set, the film chain skips TMDb and falls through to
Wikidata directly.

---

## HTTP API

### `POST /identify`

Multipart upload of the video (`file`). Stages it for `/analyze` and reads its
MP4 tags. Returns `{staging_id, original_name, film}`, where `film` holds
whatever the tags provided, and the file's name as the `title` when they have
none (`Sunset_Boulevard.mp4` → `Sunset Boulevard`).

### `POST /film/search`

JSON body with any of `imdb_id`, `tmdb_id`, `title`, `year`. Returns
`{candidates: [...]}`, the films and series to choose from, each with `tmdb_id`,
`media_type` (`"movie"` or `"tv"`), `title`, `original_title`, `year`,
`overview`, `poster_url` and `match` (`"tmdb_id"` or `"imdb_id"` when a given ID
points to it). A film found without TMDb also has
`film`, its full record, already looked up. `502` on an unexpected failure.

### `POST /film/lookup`

JSON body with any of `imdb_id`, `tmdb_id`, `title`, `year`, and `media_type`
(`"tv"` when the TMDb ID is a series'). Runs the film chain (TMDb → Wikidata)
and returns `{film: {...}}`; `502` on an unexpected failure.

### Composer progress

The composer lookup has no endpoint of its own. The jobs `/analyze` and
`/resume` start stream it (`GET /jobs/{id}/events`) as
`{"step": "enriching", "detail": "<done>/<total>"}` events, counting songs (a
song that recurs in the film is looked up once).

---

## Realistic timing

Per cue without cache hits (4 sequential MB calls × 1 s rate-limit sleep, plus
Wikidata fallback ~0.5 s) is roughly **~4.5 s/cue**. A song whose ISRC leads to
no authors, or without one, takes longer: the recording search adds up to 7
calls, and the work search up to 5, besides those for the authors.

| Scenario | Approx. time |
|---|---|
| 30 cues, all unique composers | ~2:15 |
| 30 cues, 5 recurring composers | ~30–60 s (cache hits skip the sleep) |
| Pop-heavy film with strong MB coverage | Faster — most chains complete |
| Score-heavy art film | Slower and lower hit rate — many cues end null or fall back to Wikidata search |

The analysis progress shows this as the **Identifying composers** step with a
`current / total` counter; cancelling the analysis also stops the lookup.

---

## Known coverage limits

- **MusicBrainz coverage is the binding constraint**, especially for film
  scores. The Shazam match identifies a commercial recording, but that
  recording may not be in MB, may have no linked work, or the work may have no
  composer artist-relation. Expect a substantial fraction of cues —
  potentially the majority for non-pop material — to come back with no
  high-confidence composer.
- **Wikidata title+artist search is unreliable.** Classical works in
  particular rarely have a label match for the form Shazam returns
  ("Symphony No. 9" vs the canonical Wikidata label). Any result from this
  fallback is rendered as low-confidence (grey italics), never as fact.
- **Director death year is informational, not authoritative for PD.** It is
  kept in the film record but not shown: the operative PD date is the
  composer's death year.
- **Series need TMDb.** Wikidata is asked as for a film:
  Wikidata's title search finds films only, and for a series found by its IMDb
  ID it has no year (a series has a start date, not a publication date) and
  takes one of its many directors.

---

## File layout

```
src/soundtrackid/metadata/
  __init__.py
  mp4_tags.py      # mutagen-based Subler-compatible MP4 atom reader
  film.py          # TMDb + Wikidata — FilmInfo + FilmLookup
  music.py         # MusicBrainz + Wikidata — ComposerInfo + MusicLookup
  enricher.py      # Pure orchestrator: composer lookup for a results dict

tests/metadata/
  test_film_parse.py         # Parser tests with checked-in JSON fixtures
  test_music_parse.py        # … plus the public-domain rules
  test_film_lookup.py        # The film chain over a fake API
  test_music_lookup.py       # The composer chain over a fake API
  test_mp4_tags.py           # Tags written into a generated video
  test_enricher_dedup.py     # One lookup per song; a failed one says why
  mock_http.py               # The fake API (httpx.MockTransport)
  fixtures/                  # API response samples
```

The parsers are pure functions (`_parse_tmdb_movie`, `_parse_wikidata_film`,
`_extract_authors`, `_artist_death`, `_parse_wikidata_composer`, …) and are
unit-tested directly against checked-in
JSON fixtures. The lookup chains run against canned responses, so the tests
need no network and no API keys (`uv run pytest tests/metadata/`).
