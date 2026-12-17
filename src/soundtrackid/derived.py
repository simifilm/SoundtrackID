"""What follows from a run's results, worked out again whenever they are read or
saved (runs.Run), so it follows the year, the film and every hand edit, and the
app, its exports and the CLI all see the same:

- each cue's rights verdict (metadata.rights), which changes with the year;
- whether a cue's music came out well after the film (anachronistic), and
  each song it could be (its alternatives);
- which work a cue is (track_key): cues with the same key are one work.
"""

import re
from typing import Any

from soundtrackid.metadata import rights
from soundtrackid.temporal import TOLERANCE


def refresh(results: dict[str, Any]) -> dict[str, Any]:
    """Work out, in place, what follows from `results`; return them."""
    year = rights.current_year()
    film = results.get("film") or {}
    cues = results.get("cues") or []
    for cue in cues:
        enrichment = cue.get("enrichment")
        if isinstance(enrichment, dict) and "authors" in enrichment:
            # An enrichment saved without its authors keeps its verdict, with
            # nothing to assess it from.
            partial = bool(enrichment.get("authors_partial"))
            enrichment.update(rights.verdict(enrichment["authors"], partial, year))
        cue["anachronistic"] = is_anachronistic(cue, film)
        for song in cue.get("alternatives") or []:
            song["anachronistic"] = is_anachronistic(song, film)
        cue["track_key"] = None
    for song in songs(cues):
        key = track_key(song)
        for cue in song:
            cue["track_key"] = key
    return results


def is_anachronistic(cue: dict[str, Any], film: dict[str, Any] | None) -> bool:
    """Whether a cue's music came out more than TOLERANCE years after the film,
    so it can't be original to it: likely a later work using the score, or one
    the provider matched wrongly. False without the film's year."""
    film = film or {}
    film_year = _int(film.get("year"))
    if not film_year:
        return False
    enrichment = cue.get("enrichment") or {}
    # The work's own (publication or composition) year, from Wikidata, decides
    # when it is known.
    original_year = _int(enrichment.get("original_year"))
    if original_year:
        return original_year > film_year + TOLERANCE
    # Else the provider's release year, often a reissue's, so only a hint, with
    # two safeguards against wrongly marking the film's own music.
    release_year = _int(cue.get("release_year"))
    if not (release_year and release_year > film_year + TOLERANCE):
        return False
    # Its composer died before the film: the work predates it.
    death_year = _int(enrichment.get("composer_death_year"))
    if death_year and death_year <= film_year:
        return False
    # By the film's own credited composer: it is the score.
    film_composer = (film.get("music_composer") or "").lower()
    names = [n.strip() for n in re.split(r",|&|\band\b", film_composer) if n.strip()]
    credited = f"{cue.get('artist') or ''} {enrichment.get('composer') or ''}".lower()
    return not any(name in credited for name in names)


def songs(cues: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The identified cues by song, in the order first heard. Two cues are one
    song when they share an ISRC (one recording, which the providers may title
    or credit differently), or their artist and their title without a version
    tag ("(Album Version)", "- Remastered 2011"), also through other cues. The
    composer lookup looks each song up once."""
    identified = [cue for cue in cues if cue.get("title")]
    parent = list(range(len(identified)))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    first: dict[str, int] = {}  # each ISRC and song key: the first cue with it
    for i, cue in enumerate(identified):
        for link in _song_links(cue):
            parent[root(i)] = root(first.setdefault(link, i))
    by_root: dict[int, list[dict[str, Any]]] = {}
    for i, cue in enumerate(identified):
        by_root.setdefault(root(i), []).append(cue)
    return list(by_root.values())


def track_key(song: list[dict[str, Any]]) -> str:
    """Which work a song (songs) is: the page of the work the composer lookup
    found for it, so that the work's other songs (a cover, a version under
    another title) have the same key; else the song's title without version
    tag, and its artist, without case and punctuation. The app's Works view
    shows the cues with the same key as one work."""
    for cue in song:
        work_url = (cue.get("enrichment") or {}).get("work_url")
        if work_url:
            return work_url
    return _song_key(song[0])


def _song_links(cue: dict[str, Any]) -> list[str]:
    """What makes another cue the same song as `cue` (songs)."""
    isrc = (cue.get("isrc") or "").strip().upper()
    # Punctuation is gone from the song key, so it can't be an "isrc:" key.
    return [_song_key(cue)] + ([f"isrc:{isrc}"] if isrc else [])


def _song_key(cue: dict[str, Any]) -> str:
    # Punctuation is gone from both, so the separator can't appear in them.
    title = base_title(cue.get("title") or "")
    return f"{normalize(title)}|{normalize(cue.get('artist'))}"


# What the providers add to a song's title to tell a recording of it: "(Album
# Version)", "[Live]", "- Remastered 2011". Only these: other additions, such as
# "(From 'Star Wars')", tell songs apart.
_YEAR = r"(?:19|20)\d\d"
_VERSION_TAG = re.compile(
    rf"(?:{_YEAR} )?(?:digital(?:ly)? )?"
    r"(?:remaster(?:ed)?|album|single|radio|extended|original mix|mono|stereo"
    r"|instrumental|edit|live\b.*)"
    rf"(?: (?:version|edit|mix|{_YEAR}))*",
    re.IGNORECASE,
)


def base_title(title: str) -> str:
    """`title` without the version tags at its end."""
    while True:
        bracketed = re.search(r"\s*(?:\(([^()]*)\)|\[([^\[\]]*)\])\s*$", title)
        if bracketed:
            rest = title[: bracketed.start()]
            tag = next(g for g in bracketed.groups() if g is not None)
        else:
            rest, dash, tag = title.rpartition(" - ")
            if not dash:
                return title
        if not rest.strip() or not _VERSION_TAG.fullmatch(tag.strip()):
            return title
        title = rest


def normalize(text: str | None) -> str:
    """`text` to compare: without case and punctuation."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


def _int(value: Any) -> int | None:
    """A year, also when a hand edit saved it as text; None for anything else."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
