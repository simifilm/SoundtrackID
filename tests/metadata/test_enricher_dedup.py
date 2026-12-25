"""Enrichment dedupes per song (one API lookup per piece), and tells a failed
lookup from finding nothing."""

from soundtrackid.metadata import enricher
from soundtrackid.metadata.music import ComposerInfo, LookupFailed

# The recordings Wikidata has, by ISRC.
WIKIDATA_PAGES = {
    "W1": "https://www.wikidata.org/wiki/Q1",
    "W2": "https://www.wikidata.org/wiki/Q2",
}


class _CountingLookup:
    """Stand-in for MusicLookup that records how often it is queried."""

    def __init__(self, *_a, **_k):
        self.calls = []

    def lookup_composer(self, isrc=None, title=None, artist=None):
        self.calls.append((title, artist))
        if title == "Busy":
            raise LookupFailed("MusicBrainz is busy (HTTP 503), also after 3 retries")
        if title == "Unknown":
            return None
        return ComposerInfo(composer=f"composer-of-{title}", composer_match="isrc")

    def isrc_wikidata(self, isrcs):
        return {i: WIKIDATA_PAGES[i] for i in isrcs if i in WIKIDATA_PAGES}


def test_the_wikidata_pages_of_a_songs_isrcs_come_with_its_lookup(monkeypatch):
    """Also when nothing else is found, which is told from a cue never looked
    up (None)."""
    monkeypatch.setattr(enricher, "MusicLookup", _CountingLookup)
    results = {
        "cues": [
            {"segment_id": "s1", "title": "Song", "artist": "A", "isrc": "W1"},
            {"segment_id": "s2", "title": "Song", "artist": "A", "isrc": "X1"},
            {"segment_id": "s3", "title": "Unknown", "artist": "B", "isrc": "W2"},
            {"segment_id": "s4", "title": "Unknown", "artist": "C", "isrc": "X2"},
        ]
    }

    enricher.enrich(results=results, http_client=None)

    song, song_again, found, nothing = (c["enrichment"] for c in results["cues"])
    assert song is song_again
    assert song["composer"] == "composer-of-Song"
    assert song["isrc_wikidata"] == {"W1": WIKIDATA_PAGES["W1"]}
    assert found == {"not_found": True, "isrc_wikidata": {"W2": WIKIDATA_PAGES["W2"]}}
    assert nothing == {"not_found": True}


def test_a_song_is_looked_up_once_for_all_its_cues(monkeypatch):
    """Its versions, and its cues without an ISRC, take the result of the one
    with it; a song without any ISRC is looked up by its title and artist."""
    counter = _CountingLookup()
    monkeypatch.setattr(enricher, "MusicLookup", lambda *_a, **_k: counter)
    results = {
        "cues": [
            {"segment_id": "s1", "title": "Night and Day", "artist": "K"},
            {
                "segment_id": "s2",
                "title": "Night and Day (Album Version)",
                "artist": "K",
                "isrc": "X1",
            },
            {"segment_id": "s3", "title": "Sally", "artist": "R"},
        ]
    }

    enricher.enrich(results=results, http_client=None)

    assert counter.calls == [("Night and Day (Album Version)", "K"), ("Sally", "R")]
    first, second, sally = results["cues"]
    assert first["enrichment"] == second["enrichment"]
    assert (
        first["enrichment"]["composer"] == "composer-of-Night and Day (Album Version)"
    )
    assert sally["enrichment"]["composer"] == "composer-of-Sally"


def test_a_failed_lookup_says_why_and_the_others_go_on(monkeypatch):
    counter = _CountingLookup()
    monkeypatch.setattr(enricher, "MusicLookup", lambda *_a, **_k: counter)
    results = {
        "cues": [
            {"segment_id": "s1", "title": "Busy", "artist": "A", "isrc": "X1"},
            {"segment_id": "s2", "title": "Busy", "artist": "A"},
            {"segment_id": "s3", "title": "Diane", "artist": "R", "isrc": "Y1"},
        ]
    }

    enricher.enrich(results=results, http_client=None)

    failed = {
        "lookup_error": "MusicBrainz is busy (HTTP 503), also after 3 retries",
        "retry": True,
    }
    busy, busy_again, diane = results["cues"]
    assert busy["enrichment"] == busy_again["enrichment"] == failed
    assert diane["enrichment"]["composer"] == "composer-of-Diane"


def test_recurring_track_enriched_once(monkeypatch):
    counter = _CountingLookup()
    monkeypatch.setattr(enricher, "MusicLookup", lambda *_a, **_k: counter)

    results = {
        "cues": [
            {
                "segment_id": "seg_001",
                "title": "Diane",
                "artist": "Erno Rapee",
                "isrc": "X1",
            },
            {
                "segment_id": "seg_002",
                "title": "Diane",
                "artist": "Erno Rapee",
                "isrc": "X1",
            },
            {
                "segment_id": "seg_003",
                "title": "La Cumparsita",
                "artist": "Matos",
                "isrc": "Y1",
            },
            {
                "segment_id": "seg_004",
                "title": "Diane",
                "artist": "Erno Rapee",
                "isrc": "X1",
            },
        ]
    }

    enricher.enrich(results=results, http_client=None)

    # One lookup per unique (title, artist), not per cue.
    assert len(counter.calls) == 2
    assert {c[0] for c in counter.calls} == {"Diane", "La Cumparsita"}

    # Every Diane cue carries the same enrichment; La Cumparsita its own.
    cues = results["cues"]
    diane = [c["enrichment"] for c in cues if c["title"] == "Diane"]
    assert all(e["composer"] == "composer-of-Diane" for e in diane)
    assert cues[2]["enrichment"]["composer"] == "composer-of-La Cumparsita"


def test_progress_counts_unique_tracks(monkeypatch):
    counter = _CountingLookup()
    monkeypatch.setattr(enricher, "MusicLookup", lambda *_a, **_k: counter)
    events = []
    results = {
        "cues": [
            {"segment_id": "s1", "title": "Diane", "artist": "R", "isrc": "X"},
            {"segment_id": "s2", "title": "Diane", "artist": "R", "isrc": "X"},
        ]
    }
    enricher.enrich(
        results=results,
        http_client=None,
        progress_cb=lambda step, **kw: events.append((step, kw.get("total"))),
    )
    starts = [t for step, t in events if step == "music_start"]
    assert starts == [1]  # one unique track, not two cues
