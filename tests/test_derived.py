"""What follows from a run's results (derived): rights, anachronism, work."""

from datetime import date

import pytest

from soundtrackid.derived import is_anachronistic, refresh, songs, track_key

FILM = {"title": "Film", "year": 1950}


@pytest.mark.parametrize(
    "cue, film, expected",
    [
        # The work's own year decides when it is known, either way.
        ({"enrichment": {"original_year": 1960}}, FILM, True),
        ({"enrichment": {"original_year": 1925}, "release_year": 2020}, FILM, False),
        # Up to 3 years later is reissue or tagging noise.
        ({"enrichment": {"original_year": 1953}}, FILM, False),
        # Else the release year, only a hint, with two safeguards against it.
        ({"release_year": 2020}, FILM, True),
        ({"release_year": 1939}, FILM, False),
        (
            {"release_year": 2020, "enrichment": {"composer_death_year": 1949}},
            FILM,
            False,  # its composer died before the film: the work predates it
        ),
        (
            {"release_year": 2020, "artist": "Franz Waxman Orchestra"},
            {**FILM, "music_composer": "Franz Waxman"},
            False,  # by the film's own composer: it is the score
        ),
        # Without the film's year, nothing is later than it.
        ({"release_year": 2020}, {"title": "Film"}, False),
        ({"release_year": 2020}, None, False),
    ],
)
def test_music_released_after_the_film(cue, film, expected):
    assert is_anachronistic(cue, film) is expected


def test_the_same_song_has_the_same_track_key():
    """Whatever the case and punctuation; accents are kept, so "Ernö" and
    "Erno" stay apart only if the providers spell them apart."""
    a = track_key([{"title": "La Cumparsita", "artist": "Matos Rodríguez"}])
    b = track_key([{"title": "la cumparsita!", "artist": "matos  rodríguez"}])

    assert a == b == "la cumparsita|matos rodríguez"


def _titles(groups):
    return [[cue["title"] for cue in group] for group in groups]


def test_versions_of_a_song_by_its_artist_are_one_song():
    cues = [
        {"title": "Night And Day (Album Version)", "artist": "Kevin Kline, Cast"},
        {"title": "Night and Day", "artist": "Kevin Kline & Cast"},
        {"title": "Night and Day - Remastered 2011", "artist": "Kevin Kline"},
        {"title": "Night and Day [Live at the Palladium]", "artist": "Kevin Kline"},
        {
            "title": "Night and Day (2004 Digital Remaster) (Mono)",
            "artist": "Kevin Kline",
        },
        {"title": None},
    ]

    assert _titles(songs(cues)) == [
        ["Night And Day (Album Version)", "Night and Day"],
        [
            "Night and Day - Remastered 2011",
            "Night and Day [Live at the Palladium]",
            "Night and Day (2004 Digital Remaster) (Mono)",
        ],
    ]


def test_other_additions_to_a_title_tell_songs_apart():
    cues = [
        {"title": "Main Title (From 'Star Wars')", "artist": "John Williams"},
        {"title": "Main Title (From 'Superman')", "artist": "John Williams"},
        {"title": "Main Title", "artist": "John Williams"},
    ]

    assert len(songs(cues)) == 3


def test_one_recording_is_one_song_whatever_it_is_called():
    """Providers title and credit the same recording (its ISRC) differently."""
    title = "George And Mary Get Hitched"
    cues = [
        {"title": title, "artist": "Dimitri Tiomkin", "isrc": "USA371220051"},
        {"title": title, "artist": "Tiomkin & His Orchestra", "isrc": "usa371220051"},
        # Without the ISRC, by its title and artist: the first through the second.
        {"title": title, "artist": "Tiomkin & His Orchestra"},
        {"title": title, "artist": "Someone Else"},
    ]

    assert [len(song) for song in songs(cues)] == [3, 1]


def test_a_work_found_makes_its_songs_one_work():
    """Covers, and recordings under another title, are the work's when the
    composer lookup found it for them; a song without it stays apart."""
    url = "https://musicbrainz.org/work/w1"
    found = {"enrichment": {"work_url": url}}
    title = "It Had to Be You"
    results = {
        "cues": [
            {"title": title, "artist": "Frank Sinatra", "isrc": "A", **found},
            {"title": title, "artist": "Frank Sinatra"},  # the same song
            {"title": "It Had To Be You", "artist": "Harry Connick Jr.", **found},
            {"title": title, "artist": "Infinity Zan"},
        ]
    }

    refresh(results)

    keys = [cue["track_key"] for cue in results["cues"]]
    assert keys == [url] * 3 + ["it had to be you|infinity zan"]


def test_refresh_adds_what_follows_to_every_cue():
    died = date.today().year - 71
    results = {
        "film": FILM,
        "cues": [
            {
                "title": "Song",
                "artist": "A",
                "release_year": 2020,
                "enrichment": {
                    "authors": [
                        {"name": "A", "roles": ["composer"], "death_year": died}
                    ],
                    "public_domain": False,  # as assessed last year
                },
            },
            {"title": None},
        ],
    }

    refresh(results)

    song, unidentified = results["cues"]
    assert (song["anachronistic"], song["track_key"]) == (True, "song|a")
    assert song["enrichment"]["public_domain"] is True
    assert (unidentified["anachronistic"], unidentified["track_key"]) == (False, None)
