"""Composer lookup: MusicBrainz (by ISRC, else by recording, else by work) →
Wikidata fallback."""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import httpx

from soundtrackid.derived import base_title, normalize
from soundtrackid.metadata import USER_AGENT, escape_sparql_string, sparql_labels
from soundtrackid.metadata.rights import current_year, verdict
from soundtrackid.models import parse_year

log = logging.getLogger(__name__)

MB_BASE = "https://musicbrainz.org/ws/2"
MB_RATE_LIMIT_SEC = 1.0
WD_BASE = "https://query.wikidata.org/sparql"

# A service that is busy (MusicBrainz answers 503 over its rate limit, Wikidata
# 429), fails (5xx) or doesn't answer is asked again after each of these pauses
# (s), or as long as it asks to wait (Retry-After, up to MAX_RETRY_AFTER).
RETRY_PAUSES = (2.0, 5.0, 10.0)
MAX_RETRY_AFTER = 60.0
_BUSY = (429, 503)
_RETRIED = (*_BUSY, 500, 502, 504)


class LookupFailed(Exception):
    """A request of the composer lookup failed: MusicBrainz or Wikidata answered
    with an error, or not at all, also when asked again. Its message says which,
    why, and whether looking it up again can help, e.g. "MusicBrainz is busy
    (HTTP 503), also after 3 retries. Look it up again later. This doesn't mean
    MusicBrainz lacks the song." Not finding anything isn't a failure: that is
    None. `retry`: whether looking it up again can help, as it can't when the
    request was refused (HTTP 400, say)."""

    def __init__(self, message: str, retry: bool = True):
        super().__init__(message)
        self.retry = retry


@dataclass
class ComposerInfo:
    composer: str | None = None
    composer_birth_year: int | None = None
    composer_death_year: int | None = None
    work_title: str | None = None
    # The work's page (MusicBrainz or Wikidata): which work it is, also when
    # another recording of it, or one under another title, is identified.
    work_url: str | None = None
    # Its ISWCs (MusicBrainz), the work's codes as the collecting societies
    # register it; sometimes more than one.
    iswcs: list[str] = field(default_factory=list)
    original_year: int | None = (
        None  # first publication/composition year of the work (Wikidata)
    )
    composer_match: Literal["isrc", "recording", "work", "search"] | None = None
    # All copyright-relevant authors of the work (Composer/Lyricist/Writer) with
    # their death years — the basis for public-domain assessment. Performers are
    # deliberately excluded (their 50-year related right is shorter than the
    # 70-year post-mortem term on the authors).
    authors: list[dict[str, Any]] = field(default_factory=list)
    latest_author_death_year: int | None = (
        None  # PD clock runs from the last surviving author
    )
    authors_complete: bool = False  # every author has a known death year
    authors_partial: bool = False  # the author set itself may be incomplete
    public_domain: bool | None = None  # None = cannot determine (unknown/living author)
    pd_presumption: bool | None = None  # presumption rule; None = not applicable
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "composer": self.composer,
            "composer_birth_year": self.composer_birth_year,
            "composer_death_year": self.composer_death_year,
            "work_title": self.work_title,
            "work_url": self.work_url,
            "iswcs": self.iswcs,
            "original_year": self.original_year,
            "composer_match": self.composer_match,
            "authors": self.authors,
            "latest_author_death_year": self.latest_author_death_year,
            "authors_complete": self.authors_complete,
            "authors_partial": self.authors_partial,
            "public_domain": self.public_domain,
            "pd_presumption": self.pd_presumption,
            "sources": self.sources,
        }


class MusicLookup:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client
        self._last_mb_call = 0.0
        # Per-instance caches; lifetime = one enrich request
        self._cache_recording: dict[str, dict] = {}
        self._cache_work: dict[str, dict] = {}
        self._cache_artist: dict[str, dict] = {}
        self._cache_wikidata_life: dict[str, tuple[int | None, int | None]] = {}
        self._cache_work_year: dict[tuple, int | None] = {}

    def lookup_composer(
        self,
        isrc: str | None = None,
        title: str | None = None,
        artist: str | None = None,
    ) -> ComposerInfo | None:
        info: ComposerInfo | None = None

        isrc = _isrc(isrc)
        if isrc:
            candidate = self._lookup_via_isrc(isrc)
            if candidate and candidate.composer:
                info = candidate

        # No ISRC, or one that leads to no authors: find the recording by its
        # title and performer instead.
        if info is None and title and artist:
            info = self._lookup_via_recording_search(title, artist)

        # Recording missed (common for reissues absent from MusicBrainz, e.g. Sunset
        # Boulevard). Fall back to finding the *work* by title and matching its
        # authors against the identified artist — this reaches the original piece.
        if info is None and title:
            info = self._lookup_via_work_title(title, artist)

        if info is None and title and artist:
            info = self._lookup_via_wikidata_search(title, artist)

        # Original work date (Wikidata publication/inception) — independent of the
        # composer resolution, and the primary signal for anachronism detection.
        original_year = None
        if title:
            names = [n for n in [(info.composer if info else None), artist] if n]
            if names:
                original_year = self._wikidata_work_year(title, names)

        if info is None:
            if original_year is None:
                return None
            info = ComposerInfo()

        info.original_year = original_year
        if original_year and "wikidata" not in info.sources:
            info.sources.append("wikidata")

        assessed = verdict(info.authors, info.authors_partial, current_year())
        for key, value in assessed.items():
            setattr(info, key, value)
        return info

    # ── MusicBrainz chain ────────────────────────────────────────────────

    def _lookup_via_isrc(self, isrc: str) -> ComposerInfo | None:
        """Resolve every copyright-relevant author (Composer/Lyricist/Writer) of
        the work behind an ISRC, with each one's death year — the basis for PD."""
        recording = self._mb_recording_by_isrc(isrc)
        if not recording:
            return None
        work = self._mb_work_for_recording(recording.get("id"))
        if not work:
            return None
        authors, used_wikidata = self._authors_from_work(work)
        if not authors:
            return None
        return self._build_from_authors(work, authors, used_wikidata, match="isrc")

    def _lookup_via_recording_search(
        self, title: str, artist: str
    ) -> ComposerInfo | None:
        """Find the recordings with this title by this performer in MusicBrainz,
        and take the work most of them are of: a single one may be linked to a
        wrong work, and many are linked to none. Those on the most releases come
        first, as they are the best kept. Unlike the work search, this finds
        covers, whose performer isn't an author."""
        title, performer = base_title(title), _lead_artist(artist)
        recordings = [
            r
            for r in self._mb_recording_search(title, performer)
            if _is_recording_of(r, title, performer)
        ]
        recordings.sort(key=lambda r: len(r.get("releases") or []), reverse=True)
        votes: Counter[str] = Counter()
        for recording in recordings[:5]:  # bound the per-song MB calls
            work = self._mb_performed_work(recording["id"])
            if work:
                votes[work["id"]] += 1
                if votes[work["id"]] == 2:  # two agree: spare the other requests
                    break
        if not votes:
            return None
        work = self._mb_work(votes.most_common(1)[0][0])
        if not work:
            return None
        authors, used_wikidata = self._authors_from_work(work)
        if not authors:
            return None
        return self._build_from_authors(work, authors, used_wikidata, match="recording")

    def _lookup_via_work_title(
        self, title: str, artist: str | None
    ) -> ComposerInfo | None:
        """Find the work by title in MusicBrainz and pick the candidate whose
        authors best match the identified artist. Recovers the original piece
        when the ISRC of a reissue isn't in MusicBrainz."""
        if not artist:  # without an artist we can't disambiguate same-titled works
            return None
        candidates = self._mb_work_search(title)
        best: dict | None = None
        best_authors: list[dict[str, Any]] | None = None
        best_wd = False
        best_score = 0
        for cand in candidates[:4]:  # bound the per-cue MB calls
            work = self._mb_work(cand.get("id"))
            if not work:
                continue
            authors, used_wd = self._authors_from_work(work)
            if not authors:
                continue
            score = _score_work_authors(authors, artist)
            if score > best_score:
                best, best_authors, best_wd, best_score = work, authors, used_wd, score
        # Require at least one author-name match.
        if not best or not best_authors or best_score <= 0:
            return None
        return self._build_from_authors(best, best_authors, best_wd, match="work")

    def _authors_from_work(self, work: dict) -> tuple[list[dict[str, Any]], bool]:
        """Collapse a work's author relations to one entry per person (merging
        roles) and resolve each one's birth and death year (MB life-span →
        Wikidata MBID). Returns (authors, used_wikidata)."""
        merged: dict[str, dict[str, Any]] = {}
        for role, artist_id, name in _extract_authors(work):
            key = artist_id or name.lower()
            entry = merged.setdefault(
                key, {"name": name, "artist_id": artist_id, "roles": []}
            )
            if role not in entry["roles"]:
                entry["roles"].append(role)

        used_wikidata = False
        authors: list[dict[str, Any]] = []
        for entry in merged.values():
            birth = death = None
            wikidata_url = None
            aid = entry["artist_id"]
            if aid:
                artist = self._mb_artist(aid) or {}
                wikidata_url = _wikidata_url(artist)
                kind = artist.get("type")
                # Life dates only for people: a band's begin/end are founding and
                # break-up, and copyright lies with its individual members.
                if kind == "Person":
                    birth = parse_year(_artist_birth(artist))
                    death = parse_year(_artist_death(artist))
                # Date missing or type unknown
                # Wikidata has birth/death only for people
                if kind in ("Person", None) and (birth is None or death is None):
                    wd_birth, wd_death = self._wikidata_life_years_by_mbid(aid)
                    if birth is None and wd_birth:
                        birth, used_wikidata = wd_birth, True
                    if death is None and wd_death:
                        death, used_wikidata = wd_death, True
            authors.append(
                {
                    "name": entry["name"],
                    "roles": entry["roles"],
                    "birth_year": birth,
                    "death_year": death,
                    "wikidata_url": wikidata_url,
                }
            )
        return authors, used_wikidata

    def _build_from_authors(
        self, work: dict, authors: list[dict[str, Any]], used_wikidata: bool, match: str
    ) -> ComposerInfo:
        # Primary composer (first author credited as composer) for display/back-compat.
        primary = next((a for a in authors if "composer" in a["roles"]), authors[0])
        sources = ["musicbrainz"] + (["wikidata"] if used_wikidata else [])
        return ComposerInfo(
            composer=primary["name"],
            composer_birth_year=primary["birth_year"],
            composer_death_year=primary["death_year"],
            work_title=work.get("title"),
            work_url=(
                f"https://musicbrainz.org/work/{work['id']}" if work.get("id") else None
            ),
            iswcs=work.get("iswcs") or [],
            composer_match=match,  # type: ignore[arg-type]
            authors=authors,
            sources=sources,
        )

    def _mb_recording_search(self, title: str, performer: str) -> list[dict]:
        query = 'recording:"%s" AND artist:"%s"' % (
            title.replace('"', ""),
            performer.replace('"', ""),
        )
        data = self._mb_get("/recording", params={"query": query, "limit": 100})
        return (data or {}).get("recordings") or []

    def _mb_work_search(self, title: str) -> list[dict]:
        query = 'work:"%s"' % title.replace('"', "")
        data = self._mb_get("/work", params={"query": query, "limit": 8})
        return (data or {}).get("works") or []

    def _mb_work(self, work_id: str | None) -> dict | None:
        if not work_id:
            return None
        cache_key = f"w:{work_id}"
        cached = self._cache_work.get(cache_key)
        if cached is not None:
            return cached or None
        data = self._mb_get(f"/work/{work_id}", params={"inc": "artist-rels"})
        self._cache_work[cache_key] = data or {}
        return data

    def _mb_recording_by_isrc(self, isrc: str) -> dict | None:
        cached = self._cache_recording.get(isrc)
        if cached is not None:
            return cached or None
        # The /isrc/{isrc} endpoint already nests recordings — no inc param needed
        data = self._mb_get(f"/isrc/{isrc}")
        recordings = (data or {}).get("recordings") or []
        first = recordings[0] if recordings else {}
        self._cache_recording[isrc] = first
        return first or None

    def _mb_work_for_recording(self, recording_id: str | None) -> dict | None:
        work = self._mb_performed_work(recording_id)
        return (self._mb_work(work["id"]) or work) if work else None

    def _mb_performed_work(self, recording_id: str | None) -> dict | None:
        """The work a recording is of, as the recording names it: its ID and
        title, without its authors."""
        if not recording_id:
            return None
        cached = self._cache_work.get(recording_id)
        if cached is not None:
            return cached or None
        data = self._mb_get(f"/recording/{recording_id}", params={"inc": "work-rels"})
        relations = (data or {}).get("relations") or []
        work = next(
            (
                r.get("work")
                for r in relations
                if r.get("type") == "performance" and r.get("work")
            ),
            None,
        )
        self._cache_work[recording_id] = work or {}
        return work

    def _mb_artist(self, artist_id: str) -> dict | None:
        cached = self._cache_artist.get(artist_id)
        if cached is not None:
            return cached or None
        data = self._mb_get(f"/artist/{artist_id}", params={"inc": "url-rels"})
        self._cache_artist[artist_id] = data or {}
        return data

    def _mb_get(self, path: str, params: dict | None = None) -> dict | None:
        """MusicBrainz's answer; None when it has no such entry. The /work search
        is much slower than direct lookups: hence the generous timeout."""
        return self._get_json(
            "MusicBrainz",
            f"{MB_BASE}{path}",
            params={"fmt": "json", **(params or {})},
            headers={"user-agent": USER_AGENT, "accept": "application/json"},
            timeout=20.0,
            pace=self._mb_pace,
        )

    def _mb_pace(self) -> None:
        """Wait out the second since the last MusicBrainz request: it asks for
        no more than 1 request/s."""
        elapsed = time.monotonic() - self._last_mb_call
        if elapsed < MB_RATE_LIMIT_SEC:
            time.sleep(MB_RATE_LIMIT_SEC - elapsed)
        self._last_mb_call = time.monotonic()

    def _get_json(
        self,
        service: str,
        url: str,
        params: dict,
        headers: dict,
        timeout: float,
        pace: Callable[[], None],
    ) -> dict | None:
        """The JSON `service` answers at `url`; None when it has no such entry
        (404). Busy, failing or not answering, it is asked again after each of
        RETRY_PAUSES; LookupFailed when that lasts, and for any other error."""
        problem, advice, wait = "", "", 0.0
        for pause in (None, *RETRY_PAUSES):
            if pause is not None:
                log.info("%s; asking again in %.0f s", problem, max(pause, wait))
                time.sleep(max(pause, wait))
            pace()
            try:
                r = self._client.get(
                    url, params=params, headers=headers, timeout=timeout
                )
            except httpx.HTTPError as exc:
                problem = f"{service} did not answer ({type(exc).__name__})"
                advice = "Check the internet connection, then look it up again."
                wait = 0.0
                continue
            if r.status_code in _RETRIED:
                state = "is busy" if r.status_code in _BUSY else "failed"
                problem = f"{service} {state} (HTTP {r.status_code})"
                # Its busy answer (503) is the same whether it has the song or
                # not: it comes before the song is looked for.
                advice = (
                    "Look it up again later. "
                    f"This doesn't mean {service} lacks the song."
                )
                wait = _retry_after(r)
                continue
            if r.status_code == 404:
                return None
            if r.status_code != 200:
                raise LookupFailed(
                    f"{service} refused the request (HTTP {r.status_code}). "
                    "Looking it up again won't help.",
                    retry=False,
                )
            try:
                return r.json()
            except ValueError:
                raise LookupFailed(
                    f"{service} sent an answer that can't be read. "
                    "Look it up again later."
                ) from None
        raise LookupFailed(
            f"{problem}, also after {len(RETRY_PAUSES)} retries. {advice}"
        )

    # ── Wikidata fallbacks ───────────────────────────────────────────────

    def _wikidata_life_years_by_mbid(
        self, mb_artist_id: str
    ) -> tuple[int | None, int | None]:
        """Look up (birth, death) year via Wikidata's P434 (MusicBrainz artist ID)
        — avoids name collisions."""
        cache_key = f"mbid:{mb_artist_id}"
        if cache_key in self._cache_wikidata_life:
            return self._cache_wikidata_life[cache_key]
        sparql = _sparql_person_life_by_mbid(mb_artist_id)
        data = self._wd_query(sparql)
        years = _parse_life_years(data) if data else (None, None)
        self._cache_wikidata_life[cache_key] = years
        return years

    def isrc_wikidata(self, isrcs: list[str]) -> dict[str, str]:
        """The Wikidata page of the recording with each of `isrcs` (P1243),
        by ISRC, uppercase; only those Wikidata has, which are few."""
        isrcs = sorted({isrc.strip().upper() for isrc in isrcs if isrc.strip()})
        if not isrcs:
            return {}
        data = self._wd_query(_sparql_recordings_by_isrc(isrcs))
        return _parse_recordings_by_isrc(data) if data else {}

    def _lookup_via_wikidata_search(
        self, title: str, artist: str
    ) -> ComposerInfo | None:
        sparql = _sparql_work_by_title_artist(title, artist)
        data = self._wd_query(sparql)
        return _parse_wikidata_composer(data) if data else None

    def _wikidata_work_year(self, title: str, names: list[str]) -> int | None:
        """Earliest publication/inception year of a musical work with this title,
        constrained to a composer/performer we already know (avoids matching the
        wrong same-titled work). Returns None when Wikidata has no such work."""
        names = [n for n in dict.fromkeys(n.strip() for n in names if n and n.strip())][
            :4
        ]
        if not title or not names:
            return None
        key = (title.lower(), tuple(sorted(n.lower() for n in names)))
        if key in self._cache_work_year:
            return self._cache_work_year[key]
        data = self._wd_query(_sparql_work_year_by_title_people(title, names))
        year = None
        if data:
            for b in (data.get("results") or {}).get("bindings") or []:
                y = parse_year((b.get("date") or {}).get("value"))
                if y:
                    year = y  # ORDER BY ASC → first bound date is the earliest
                    break
        self._cache_work_year[key] = year
        return year

    def _wd_query(self, sparql: str) -> dict | None:
        return self._get_json(
            "Wikidata",
            WD_BASE,
            params={"query": sparql, "format": "json"},
            headers={
                "accept": "application/sparql-results+json",
                "user-agent": USER_AGENT,
            },
            timeout=15.0,
            pace=lambda: time.sleep(0.05),
        )


# ── Pure parsers (testable without network) ──────────────────────────────


# Copyright-relevant authorship roles on a MusicBrainz *work*. "writer" covers a
# person who wrote both music and lyrics. Performer/arranger etc. are excluded:
# performers hold a shorter (50-year) related right, not the 70-year author term.
_AUTHOR_ROLES = ("composer", "lyricist", "writer")


def _extract_authors(work: dict) -> list[tuple[str, str | None, str]]:
    """Return (role, artist_mbid, name) for each author relation of a work."""
    authors: list[tuple[str, str | None, str]] = []
    for rel in work.get("relations") or []:
        role = rel.get("type")
        if role not in _AUTHOR_ROLES:
            continue
        artist = rel.get("artist") or {}
        name = artist.get("name")
        if name:
            authors.append((role, artist.get("id"), name))
    return authors


def _normalize_name(s: str | None) -> str:
    """Lowercase, strip accents and punctuation — for matching person names
    across sources (e.g. 'Ernö Rapée' ↔ 'Erno Rapee')."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", " ", s.lower()).strip()


_ARTIST_SEPARATOR = re.compile(r",|\s(?:&|and|feat\.?|ft\.?)\s", re.IGNORECASE)


def _lead_artist(artist: str) -> str:
    """The first of the artists a provider credits: MusicBrainz may credit the
    others differently, or not at all."""
    return _ARTIST_SEPARATOR.split(artist)[0].strip()


def _words(text: str | None) -> str:
    """`text` to compare across sources: without case, accents and punctuation.
    Keeps other alphabets, unlike _normalize_name."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return normalize("".join(c for c in decomposed if not unicodedata.combining(c)))


def _is_recording_of(recording: dict, title: str, performer: str) -> bool:
    """Whether a hit of the recording search has this title, whatever version of
    it, and credits this performer, by the name on the release or their own."""
    if _words(base_title(recording.get("title") or "")) != _words(title):
        return False
    credited = " ".join(
        f"{credit.get('name')} {(credit.get('artist') or {}).get('name')}"
        for credit in recording.get("artist-credit") or []
    )
    names = set(_words(performer).split())
    return bool(names) and names <= set(_words(credited).split())


def _score_work_authors(authors: list[dict[str, Any]], artist_str: str | None) -> int:
    """How many of a work's authors appear in the identified artist string — used
    to pick the right same-titled MusicBrainz work. Matches on the surname (last
    name token) or any distinctive name token (len ≥ 5), which tolerates provider
    misspellings and compound surnames (e.g. 'Matos Rodríguez' ↔ 'Matos Rodriquez')."""
    tokens = set(_normalize_name(artist_str).split())
    if not tokens:
        return 0
    score = 0
    for a in authors:
        parts = _normalize_name(a.get("name")).split()
        if not parts:
            continue
        if parts[-1] in tokens or any(p in tokens for p in parts if len(p) >= 5):
            score += 1
    return score


_ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")


def _isrc(text: str | None) -> str | None:
    """`text` as MusicBrainz takes an ISRC: uppercase, without hyphens or
    spaces. None when it isn't one: MusicBrainz refuses it (HTTP 400), which
    would fail the lookup, where the song's title and artist can still find it."""
    isrc = re.sub(r"[\s-]", "", text or "").upper()
    return isrc if _ISRC.fullmatch(isrc) else None


def _retry_after(response: httpx.Response) -> float:
    """How long a busy service asks to wait (Retry-After, in seconds), up to
    MAX_RETRY_AFTER; 0 when it doesn't say in seconds."""
    try:
        return min(float(response.headers.get("retry-after", 0)), MAX_RETRY_AFTER)
    except ValueError:
        return 0.0


def _wikidata_entity_url(uri: str | None) -> str | None:
    """SPARQL returns entity URIs (…/entity/Q42); the readable page is …/wiki/Q42."""
    if not uri:
        return None
    m = re.search(r"(Q\d+)$", uri)
    return f"https://www.wikidata.org/wiki/{m.group(1)}" if m else None


def _wikidata_url(artist: dict) -> str | None:
    """The artist's Wikidata page from MusicBrainz's url-rels - the same
    cross-reference Wikidata mirrors as P434, so it names the person whose life
    dates we read there."""
    for rel in artist.get("relations") or []:
        if rel.get("type") == "wikidata":
            url = (rel.get("url") or {}).get("resource")
            if url:
                return url
    return None


def _artist_birth(artist: dict) -> str | None:
    life = artist.get("life-span") or {}
    return life.get("begin")


def _artist_death(artist: dict) -> str | None:
    life = artist.get("life-span") or {}
    return life.get("end")


def _parse_life_years(data: dict) -> tuple[int | None, int | None]:
    """First (birth, death) years found in Wikidata result rows."""
    bindings = (data.get("results") or {}).get("bindings") or []

    def first(key: str) -> int | None:
        for b in bindings:
            year = parse_year((b.get(key) or {}).get("value"))
            if year:
                return year
        return None

    return first("birth"), first("death")


def _parse_wikidata_composer(data: dict) -> ComposerInfo | None:
    bindings = (data.get("results") or {}).get("bindings") or []
    if not bindings:
        return None
    b = bindings[0]
    composer = (b.get("composerLabel") or {}).get("value")
    if not composer:
        return None
    work = (b.get("workLabel") or {}).get("value")
    birth = parse_year((b.get("birth") or {}).get("value"))
    death = parse_year((b.get("death") or {}).get("value"))
    return ComposerInfo(
        composer=composer,
        composer_birth_year=birth,
        composer_death_year=death,
        work_title=work,
        work_url=_wikidata_entity_url((b.get("work") or {}).get("value")),
        composer_match="search",
        # This query asks for P86 (composer) only - a lyricist or co-writer may
        # exist and stay unseen, so the set is flagged partial and the PD verdict
        # stays one-sided (see rights._pd_status).
        authors=[
            {
                "name": composer,
                "roles": ["composer"],
                "birth_year": birth,
                "death_year": death,
                "wikidata_url": _wikidata_entity_url(
                    (b.get("composer") or {}).get("value")
                ),
            }
        ],
        authors_partial=True,
        sources=["wikidata"],
    )


def _parse_recordings_by_isrc(data: dict) -> dict[str, str]:
    """Each ISRC's recording page from Wikidata result rows: the first, should
    Wikidata have several items with it."""
    pages: dict[str, str] = {}
    for b in (data.get("results") or {}).get("bindings") or []:
        isrc = (b.get("isrc") or {}).get("value")
        page = _wikidata_entity_url((b.get("item") or {}).get("value"))
        if isrc and page:
            pages.setdefault(isrc, page)
    return pages


def _sparql_recordings_by_isrc(isrcs: list[str]) -> str:
    """The items with one of `isrcs` as their ISRC (P1243)."""
    values = " ".join(f'"{escape_sparql_string(isrc)}"' for isrc in isrcs)
    return f"""
SELECT ?isrc ?item WHERE {{
  VALUES ?isrc {{ {values} }}
  ?item wdt:P1243 ?isrc.
}}
ORDER BY ?isrc ?item
""".strip()


def _sparql_person_life_by_mbid(mb_artist_id: str) -> str:
    """Find birth (P569) and death (P570) for the person identified by MusicBrainz
    artist ID — avoids name collisions."""
    safe = escape_sparql_string(mb_artist_id)
    return f"""
SELECT ?birth ?death WHERE {{
  ?person wdt:P434 "{safe}".
  OPTIONAL {{ ?person wdt:P569 ?birth. }}
  OPTIONAL {{ ?person wdt:P570 ?death. }}
}}
LIMIT 1
""".strip()


def _sparql_work_year_by_title_people(title: str, names: list[str]) -> str:
    """Earliest date of a musical work with `title`, whose composer (P86) or
    performer (P175) is one of `names`. Constraining by the people keeps the match
    fast and unambiguous."""
    values = " ".join(sparql_labels(n) for n in names)
    return f"""
SELECT ?date WHERE {{
  VALUES ?pname {{ {values} }}
  ?person rdfs:label ?pname.
  VALUES ?title {{ {sparql_labels(title)} }}
  ?work wdt:P31/wdt:P279* wd:Q2188189;
        rdfs:label ?title.
  {{ ?work wdt:P86 ?person. }} UNION {{ ?work wdt:P175 ?person. }}
  OPTIONAL {{ ?work wdt:P577 ?pub. }}
  OPTIONAL {{ ?work wdt:P571 ?inc. }}
  BIND(COALESCE(?pub, ?inc) AS ?date)
  FILTER(BOUND(?date))
}}
ORDER BY ASC(?date)
LIMIT 3
""".strip()


def _sparql_work_by_title_artist(title: str, artist: str) -> str:
    return f"""
SELECT ?work ?workLabel ?composerLabel ?composer ?birth ?death WHERE {{
  VALUES ?title {{ {sparql_labels(title)} }}
  ?work wdt:P31/wdt:P279* wd:Q207628;
        rdfs:label ?title.
  OPTIONAL {{ ?work wdt:P86 ?composer.
             OPTIONAL {{ ?composer wdt:P569 ?birth. }}
             OPTIONAL {{ ?composer wdt:P570 ?death. }} }}
  OPTIONAL {{ ?work wdt:P175 ?performer.
             VALUES ?artist {{ {sparql_labels(artist)} }}
             ?performer rdfs:label ?artist. }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,mul". }}
}}
LIMIT 1
""".strip()
