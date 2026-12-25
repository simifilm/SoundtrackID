"""Pure orchestrator: enrich a results dict with composer metadata."""

from __future__ import annotations

import logging
from typing import Any, Callable

import httpx

from soundtrackid.derived import songs
from soundtrackid.metadata.music import LookupFailed, MusicLookup

log = logging.getLogger(__name__)

ProgressCb = Callable[..., None]


def enrich(
    results: dict[str, Any],
    http_client: httpx.Client,
    progress_cb: ProgressCb | None = None,
) -> dict[str, Any]:
    """Enrich a results.json dict in place and return it.

    Looks up the composer of every identified song (MusicBrainz → Wikidata),
    once per song (derived.songs: the cues of one recording, or of its versions
    by the same artist), by the ISRC of one of its cues when one has it, and
    gives the result to each of its cues. With it, as "isrc_wikidata",
    the Wikidata page of each of the song's ISRCs that Wikidata has. Finding
    nothing gives them {"not_found": True}, told from a cue never looked up
    (None). A lookup that fails, as when MusicBrainz is busy, gives them
    {"lookup_error": why, "retry": whether looking it up again can help}
    instead, so that it is told from finding nothing.

    progress_cb signature: progress_cb(step: str, **kwargs). Steps emitted:
    music_start, music_cue (once per song), music_done.
    """
    cb = progress_cb or (lambda *_a, **_k: None)

    looked_up = songs(results.get("cues") or [])
    total = len(looked_up)
    cb("music_start", total=total)

    music_lookup = MusicLookup(http_client)
    for index, song in enumerate(looked_up, start=1):
        cue = next((c for c in song if _has_isrc(c)), song[0])
        try:
            enrichment = _enrich_cue(cue, music_lookup)
            enrichment_dict = (
                enrichment.to_dict() if enrichment else {"not_found": True}
            )
            pages = music_lookup.isrc_wikidata(
                [c["isrc"] for c in song if _has_isrc(c)]
            )
            if pages:
                enrichment_dict = {**enrichment_dict, "isrc_wikidata": pages}
        except LookupFailed as exc:
            log.warning("Composer lookup of %r failed: %s", cue.get("title"), exc)
            enrichment_dict = {"lookup_error": str(exc), "retry": exc.retry}
        for c in song:
            c["enrichment"] = enrichment_dict
        cb(
            "music_cue",
            index=index,
            total=total,
            segment_id=cue.get("segment_id"),
            enrichment=enrichment_dict,
        )

    cb("music_done")

    return results


def _has_isrc(cue: dict[str, Any]) -> bool:
    return bool(cue.get("isrc"))


def _enrich_cue(cue: dict[str, Any], music_lookup: MusicLookup):
    return music_lookup.lookup_composer(
        isrc=cue.get("isrc"),
        title=cue.get("title"),
        artist=cue.get("artist"),
    )
