"""Tests for the composer lookup chain MusicBrainz → Wikidata, over a fake API."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from soundtrackid.metadata import USER_AGENT, music
from soundtrackid.metadata.music import LookupFailed, MusicLookup
from tests.metadata.mock_http import mock_client

FIXTURES = Path(__file__).parent / "fixtures"
MB = "musicbrainz.org/ws/2"
WIKIDATA = "query.wikidata.org/sparql"
ISRC = "DEAAA0000001"
ISWC = "T-000.000.001-0"
WORK_ID = "10c1a66a-8166-32ec-a00f-540f111ce7a3"  # mb_work_with_composer.json
BEETHOVEN_ID = "1f9df192-a621-4f54-8850-2c5373b7eac9"
BEETHOVEN = {"type": "Person", "life-span": {"begin": "1770-12-17", "end": "1827"}}
NO_ROWS = {"results": {"bindings": []}}


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    """Record the waits (MusicBrainz's 1 request/s, back-off) instead of sleeping."""
    waits = []
    fake_time = SimpleNamespace(sleep=waits.append, monotonic=time.monotonic)
    monkeypatch.setattr(music, "time", fake_time)
    return waits


def _isrc_chain(artist=BEETHOVEN) -> dict:
    """MusicBrainz: ISRC → recording → work → its composer, Beethoven."""
    return {
        f"{MB}/isrc/{ISRC}": {"recordings": [{"id": "rec1"}]},
        f"{MB}/recording/rec1": {
            "relations": [{"type": "performance", "work": {"id": "work1"}}]
        },
        f"{MB}/work/work1": {**load("mb_work_with_composer.json"), "iswcs": [ISWC]},
        f"{MB}/artist/{BEETHOVEN_ID}": artist,
    }


def _wikidata(life=NO_ROWS, work_year=NO_ROWS, composer_search=NO_ROWS):
    """Answer Wikidata's three queries: an artist's life years by MusicBrainz
    ID, a work's year, and the composer search by title and artist."""

    def answer(request):
        query = request.url.params["query"]
        if "wdt:P434" in query:
            return life
        if "wd:Q2188189" in query:
            return work_year
        if "wd:Q207628" in query:
            return composer_search
        return 400

    return answer


def test_isrc_chain_resolves_the_composer():
    year = {"results": {"bindings": [{"date": {"value": "1808-12-22T00:00:00Z"}}]}}
    routes = {**_isrc_chain(), WIKIDATA: _wikidata(work_year=year)}
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=ISRC, title="Symphony No. 5", artist="Berliner Philharmoniker"
    )

    assert info.composer == "Ludwig van Beethoven"
    assert (info.composer_birth_year, info.composer_death_year) == (1770, 1827)
    assert info.work_title == "Symphony no. 5 in C minor, op. 67"
    assert info.work_url == f"https://musicbrainz.org/work/{WORK_ID}"
    assert info.iswcs == [ISWC]
    assert info.composer_match == "isrc"
    assert info.original_year == 1808
    assert info.sources == ["musicbrainz", "wikidata"]
    assert info.public_domain is True and info.authors_complete is True

    mb = [r for r in requests if r.url.host == "musicbrainz.org"]
    assert [r.url.path for r in mb] == [
        f"/ws/2/isrc/{ISRC}",
        "/ws/2/recording/rec1",
        "/ws/2/work/work1",
        f"/ws/2/artist/{BEETHOVEN_ID}",
    ]
    assert [r.url.params.get("inc") for r in mb] == [
        None,
        "work-rels",
        "artist-rels",
        "url-rels",
    ]
    for r in mb:
        assert r.url.params["fmt"] == "json"
        assert r.headers["user-agent"] == USER_AGENT


def test_repeated_track_is_served_from_the_cache():
    client, requests = mock_client({**_isrc_chain(), WIKIDATA: _wikidata()})
    lookup = MusicLookup(client)
    first = lookup.lookup_composer(isrc=ISRC, title="Symphony No. 5", artist="X")
    calls = len(requests)
    second = lookup.lookup_composer(isrc=ISRC, title="Symphony No. 5", artist="X")

    assert len(requests) == calls
    assert second.composer == first.composer


def test_musicbrainz_calls_wait_a_second_apart(sleeps):
    client, requests = mock_client(_isrc_chain())
    MusicLookup(client).lookup_composer(isrc=ISRC)

    assert len(requests) == 4
    assert len(sleeps) == 3 and all(0.9 < s <= 1.0 for s in sleeps)


def test_a_busy_musicbrainz_is_asked_again_after_growing_pauses(sleeps):
    answers = iter([503, 503, {"recordings": [{"id": "rec1"}]}])
    routes = {**_isrc_chain(), f"{MB}/isrc/{ISRC}": lambda request: next(answers)}
    client, _ = mock_client(routes)
    info = MusicLookup(client).lookup_composer(isrc=ISRC)

    assert info.composer == "Ludwig van Beethoven"
    # Backed off before each retry; the shorter waits are the 1 request/s.
    assert [s for s in sleeps if s > 1] == [2.0, 5.0]


def test_a_service_asking_to_wait_is_waited_for(sleeps):
    answers = iter([httpx.Response(429, headers={"retry-after": "30"}), NO_ROWS])
    routes = {**_isrc_chain(), WIKIDATA: lambda request: next(answers)}
    client, _ = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=ISRC, title="Symphony No. 5", artist="X"
    )

    assert info.composer == "Ludwig van Beethoven"
    assert 30.0 in sleeps


def test_musicbrainz_busy_for_good_fails_the_lookup_and_says_why(sleeps):
    """Not "nothing found", and no fallback to the work by title, which would
    hide the failure behind a less certain match."""
    client, requests = mock_client({**_isrc_chain(), f"{MB}/isrc/{ISRC}": 503})

    with pytest.raises(
        LookupFailed,
        match=r"^MusicBrainz is busy \(HTTP 503\), also after 3 retries\. Look it up "
        r"again later\. This doesn't mean MusicBrainz lacks the song\.$",
    ):
        MusicLookup(client).lookup_composer(
            isrc=ISRC, title="Symphony No. 5", artist="Ludwig van Beethoven"
        )

    assert [r.url.path for r in requests] == [f"/ws/2/isrc/{ISRC}"] * 4
    assert [s for s in sleeps if s > 1] == [2.0, 5.0, 10.0]


@pytest.mark.parametrize(
    "answer, why, retry",
    [
        (
            httpx.ConnectError("down"),
            r"^MusicBrainz did not answer \(ConnectError\), also after 3 retries\. "
            r"Check the internet connection, then look it up again\.$",
            True,
        ),
        (
            503,
            r"^MusicBrainz is busy \(HTTP 503\), also after 3 retries\. Look it up "
            r"again later\. This doesn't mean MusicBrainz lacks the song\.$",
            True,
        ),
        (
            502,
            r"^MusicBrainz failed \(HTTP 502\), also after 3 retries\. Look it up "
            r"again later\. This doesn't mean MusicBrainz lacks the song\.$",
            True,
        ),
        (
            400,
            r"^MusicBrainz refused the request \(HTTP 400\)\. "
            r"Looking it up again won't help\.$",
            False,
        ),
        (
            httpx.Response(200, text="<html>"),
            r"^MusicBrainz sent an answer that can't be read\. "
            r"Look it up again later\.$",
            True,
        ),
    ],
    ids=["network-down", "busy", "server-error", "refused", "unreadable"],
)
def test_a_failed_request_fails_the_lookup(answer, why, retry):
    """Saying whether looking it up again can help."""
    client, _ = mock_client({f"{MB}/isrc/{ISRC}": answer})

    with pytest.raises(LookupFailed, match=why) as failed:
        MusicLookup(client).lookup_composer(isrc=ISRC)

    assert failed.value.retry is retry


def test_a_failed_wikidata_query_fails_the_lookup():
    client, _ = mock_client({**_isrc_chain(), WIKIDATA: 503})

    with pytest.raises(LookupFailed, match=r"^Wikidata is busy \(HTTP 503\)"):
        MusicLookup(client).lookup_composer(
            isrc=ISRC, title="Symphony No. 5", artist="X"
        )


def _recording(id, title, artist, releases=1):
    """A hit of MusicBrainz's recording search, on so many releases."""
    credit = [{"name": artist, "artist": {"id": f"id of {artist}", "name": artist}}]
    return {
        "id": id,
        "title": title,
        "artist-credit": credit,
        "releases": [{"id": f"release{n}"} for n in range(releases)],
    }


def _works_of(**work_ids) -> dict:
    """MusicBrainz: the work each recording is of; None for one without."""
    return {
        f"{MB}/recording/{recording}": {
            "relations": [{"type": "performance", "work": {"id": work}}] if work else []
        }
        for recording, work in work_ids.items()
    }


def _work(title, composer) -> dict:
    artist = {"id": composer, "name": composer}
    return {"title": title, "relations": [{"type": "composer", "artist": artist}]}


@pytest.mark.parametrize("isrc", [None, ISRC], ids=["no-isrc", "unknown-isrc"])
def test_a_cover_is_found_by_its_recording(isrc):
    """Its performer isn't an author, so the work search can't find it. Accents,
    punctuation and version tags may differ, and only the first artist counts."""
    hit = _recording("rec1", "It\u2019s De\u2010Lovely", "R\u00f3bbie Williams")
    routes = {
        f"{MB}/recording": {"recordings": [hit]},
        **_works_of(rec1="work1"),
        f"{MB}/work/work1": {"id": "work1", **_work("It's De-Lovely", "Cole Porter")},
        WIKIDATA: _wikidata(),
    }
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=isrc,
        title="It's De-Lovely (Album Version)",
        artist="Robbie Williams & His Orchestra",
    )

    assert info.composer == "Cole Porter"
    assert info.work_url == "https://musicbrainz.org/work/work1"
    assert info.composer_match == "recording"
    search = next(r for r in requests if r.url.path == "/ws/2/recording")
    assert (
        search.url.params["query"]
        == 'recording:"It\'s De-Lovely" AND artist:"Robbie Williams"'
    )
    assert "/ws/2/work" not in [r.url.path for r in requests]


@pytest.mark.parametrize("isrc", ["deaaa0000001", "DE-AAA-00-00001", " DEAAA0000001"])
def test_an_isrc_is_asked_for_as_musicbrainz_takes_it(isrc):
    """Uppercase, without hyphens or spaces: MusicBrainz refuses any other
    (HTTP 400, "Invalid isrc.")."""
    client, requests = mock_client(_isrc_chain())

    info = MusicLookup(client).lookup_composer(isrc=isrc)

    assert info.composer == "Ludwig van Beethoven"
    assert requests[0].url.path == f"/ws/2/isrc/{ISRC}"


def test_what_isnt_an_isrc_is_not_asked_for_but_the_title_is():
    """MusicBrainz would refuse it (HTTP 400), failing the whole lookup."""
    malformed = "ANGH150305462255016"  # as a provider named it
    hit = _recording("rec1", "Night and Day", "Fred Astaire")
    routes = {
        f"{MB}/isrc/{malformed}": 400,
        f"{MB}/recording": {"recordings": [hit]},
        **_works_of(rec1="work1"),
        f"{MB}/work/work1": {"id": "work1", **_work("Night and Day", "Cole Porter")},
        WIKIDATA: _wikidata(),
    }
    client, requests = mock_client(routes)

    info = MusicLookup(client).lookup_composer(
        isrc=malformed, title="Night and Day", artist="Fred Astaire"
    )

    assert info.composer == "Cole Porter"
    assert not [r for r in requests if r.url.path.startswith("/ws/2/isrc/")]


def _asked_recordings(requests) -> list[str]:
    return [r.url.path.split("/")[-1] for r in requests if "/recording/" in r.url.path]


def test_the_work_two_recordings_agree_on_wins():
    """One recording may be linked to a wrong work, or to none. Those on the
    most releases are asked first, and no more once two agree."""
    hits = [
        _recording(f"rec{n}", "It Had to Be You", "Harry", releases=9 - n)
        for n in (5, 4, 3, 2, 1)
    ]
    routes = {
        f"{MB}/recording": {"recordings": hits},
        **_works_of(rec1="wrong", rec2=None, rec3="right", rec4="right", rec5="right"),
        f"{MB}/work/wrong": _work("It Had to Be You", "Harry"),
        f"{MB}/work/right": _work("It Had to Be You", "Isham Jones"),
        WIKIDATA: _wikidata(),
    }
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(title="It Had to Be You", artist="Harry")

    assert info.composer == "Isham Jones"
    assert _asked_recordings(requests) == ["rec1", "rec2", "rec3", "rec4"]


def test_no_more_than_five_recordings_are_asked_for_their_work():
    hits = [_recording(f"rec{n}", "It Had to Be You", "Harry") for n in range(1, 8)]
    routes = {f"{MB}/recording": {"recordings": hits}, WIKIDATA: _wikidata()}
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(title="It Had to Be You", artist="Harry")

    assert info is None
    assert len(_asked_recordings(requests)) == 5


def test_recordings_of_another_song_or_artist_dont_count():
    hits = [
        _recording("rec1", "Night and Day Blues", "Frank Sinatra"),
        _recording("rec2", "Night and Day", "Frank Zappa"),
    ]
    routes = {
        f"{MB}/recording": {"recordings": hits},
        **_works_of(rec1="work1", rec2="work1"),
        f"{MB}/work/work1": _work("Night and Day", "Cole Porter"),
        WIKIDATA: _wikidata(),
    }
    client, _ = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        title="Night and Day", artist="Frank Sinatra"
    )

    assert info is None


def test_unknown_isrc_falls_back_to_the_work_by_title():
    mahler_work = {
        "id": "work0",
        "title": "Symphony No. 5",
        "relations": [
            {"type": "composer", "artist": {"id": "mahler", "name": "Gustav Mahler"}}
        ],
    }
    routes = {
        f"{MB}/work": {"works": [{"id": "work0"}, {"id": "work1"}]},
        f"{MB}/work/work0": mahler_work,
        f"{MB}/work/work1": load("mb_work_with_composer.json"),
        f"{MB}/artist/mahler": {"type": "Person", "life-span": {"end": "1911"}},
        f"{MB}/artist/{BEETHOVEN_ID}": BEETHOVEN,
        WIKIDATA: _wikidata(),
    }
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=ISRC, title="Symphony No. 5", artist="Ludwig van Beethoven"
    )

    # Of the same-titled works, the one whose composer matches the artist wins
    assert info.composer == "Ludwig van Beethoven"
    assert info.composer_match == "work"
    search = next(r for r in requests if r.url.path == "/ws/2/work")
    assert search.url.params["query"] == 'work:"Symphony No. 5"'


def test_wikidata_search_is_the_last_resort():
    routes = {
        f"{MB}/work": {"works": []},
        WIKIDATA: _wikidata(composer_search=load("wikidata_composer_search.json")),
    }
    client, _ = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=ISRC, title="Symphony No. 9", artist="Ludwig van Beethoven"
    )

    assert info.composer == "Ludwig van Beethoven"
    assert info.composer_death_year == 1827
    assert info.composer_match == "search"
    # The search only finds the composer, so other authors may be missing: no
    # public-domain verdict
    assert info.authors_partial is True and info.public_domain is None


def test_death_year_from_wikidata_when_musicbrainz_lacks_it():
    artist = {"type": "Person", "life-span": {"begin": "1932"}}
    routes = {
        **_isrc_chain(artist=artist),
        WIKIDATA: _wikidata(life=load("wikidata_death_only.json")),
    }
    client, requests = mock_client(routes)
    info = MusicLookup(client).lookup_composer(isrc=ISRC)

    assert (info.composer_birth_year, info.composer_death_year) == (1932, 2020)
    assert info.sources == ["musicbrainz", "wikidata"]
    assert info.public_domain is False  # died 2020, protected for 70 years
    wikidata = next(r for r in requests if r.url.host == "query.wikidata.org")
    assert f'wdt:P434 "{BEETHOVEN_ID}"' in wikidata.url.params["query"]


def test_the_wikidata_page_of_each_isrc_wikidata_has():
    """Few ISRCs are on Wikidata: those that aren't get no page."""
    item = "http://www.wikidata.org/entity/Q108874415"
    rows = {
        "results": {"bindings": [{"isrc": {"value": "USSM1"}, "item": {"value": item}}]}
    }
    client, requests = mock_client({WIKIDATA: rows})

    pages = MusicLookup(client).isrc_wikidata(["ussm1 ", "USSM2", "USSM1"])

    assert pages == {"USSM1": "https://www.wikidata.org/wiki/Q108874415"}
    [request] = requests
    query = request.url.params["query"]
    assert 'VALUES ?isrc { "USSM1" "USSM2" }' in query
    assert "?item wdt:P1243 ?isrc" in query


def test_no_isrcs_no_wikidata_query():
    client, requests = mock_client({})

    assert MusicLookup(client).isrc_wikidata([]) == {}
    assert requests == []


def test_nothing_found_gives_none():
    routes = {f"{MB}/work": {"works": []}, WIKIDATA: NO_ROWS}  # the ISRC: 404
    client, _ = mock_client(routes)
    info = MusicLookup(client).lookup_composer(
        isrc=ISRC, title="Untitled", artist="Nobody"
    )
    assert info is None
