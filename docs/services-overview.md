# Services and APIs overview

Consolidated reference of every external service SoundtrackID uses: its purpose,
the access it needs, and notes on when a provider is excluded or unavailable.
Handover companion to `detection-providers.md` and `metadata-enrichment.md`.

## Music identification

| Service | Purpose | Required access | Env vars | Notes / exclusion reason |
|---------|---------|-----------------|----------|--------------------------|
| ACRCloud | Primary music identification. Returns a ranked candidate list used for majority voting and temporal reranking. | ACRCloud project (host + access key/secret) | `ACRCLOUD_HOST`, `ACRCLOUD_ACCESS_KEY`, `ACRCLOUD_ACCESS_SECRET` | Default provider. Rate-limited (error 3xxx); the pipeline saves partial results and can resume. Wrong keys (3001, 3014) stop the run with a message instead. |
| AudD | Second identification provider; participates in ensemble voting. | AudD API token | `AUDD_API_TOKEN` | Gives no match score (only ACRCloud does, kept in each cue's candidates), so the ensemble breaks ties by provider priority. The limit code 901 triggers resume; an invalid token (900) stops the run with a message. |
| Shazam (shazamio) | Third identification provider (ensemble). Unofficial Shazam client. | None (no key) | - | Fallback when native ShazamKit is unavailable (see below). |
| Shazam (native ShazamKit) | Official Apple music matching via a bundled Swift helper. | ShazamKit App Service on the helper's App ID (`ch.uzh.soundtrackid.shazamkit-match`) + its Developer ID profile embedded in the helper bundle | - | Active in signed macOS builds whose signing certificate is listed in the helper profile; otherwise, and on Windows, falls back to shazamio. |

## Metadata enrichment

| Service | Purpose | Required access | Env vars | Notes / exclusion reason |
|---------|---------|-----------------|----------|--------------------------|
| TMDb | Film metadata (title, year, director) and IMDb id bridge. | TMDb API v4 bearer token (preferred) or v3 key | `FIWI_TMDB_API_TOKEN`, `FIWI_TMDB_KEY` | Primary film source; Wikidata is the fallback. |
| MusicBrainz | Composer / lyricist / writer and work metadata via the ISRC chain from identified cues, plus lookups of the recording by title and performer and of the work by title. | None (public API, User-Agent only) | - | No key. Public rate limits apply; client uses timeouts and retries. |
| Wikidata | Fallback for film and composer metadata, original release year, composer death year (public-domain check). | None (public SPARQL/API) | - | Fallback only. |

## Build / distribution

| Service | Purpose | Required access | Env vars | Notes |
|---------|---------|-----------------|----------|-------|
| Apple Developer ID + notarization | Sign and notarize the macOS app so it runs without Gatekeeper warnings. | Developer ID Application certificate in keychain + App Store Connect API key (.p8) | `APPLE_SIGNING_IDENTITY`, `APPLE_TEAM_ID`, `APPLE_API_KEY`, `APPLE_API_ISSUER`, `APPLE_API_KEY_PATH` | Registered under the UZH Filmwissenschaft Apple account (team VA5P3GGHKQ). The .p8 key must never be committed or bundled. |

## Key handling

- Keys are read from `.env.dev` and `.env` (both gitignored) at startup and can
  be overridden per install through the in-app settings page, which persists them
  to `settings.json` (gitignored) and pushes them into the process environment.
- `.env` ships in the app, so it holds only the TMDb keys every install shares;
  the build stops if it holds any other. Provider and signing keys go in
  `.env.dev`, which is never bundled.
- No key is committed to the repository. Handover of the actual key values is a
  manual step outside git.
