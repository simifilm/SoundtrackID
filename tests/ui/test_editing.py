"""Editing the identified tracks: corrections are saved to the run."""

import re

import pytest
from playwright.sync_api import expect

from tests.ui.helpers import cue, make_run, open_run, saved

pytestmark = pytest.mark.browser

COMPOSER = {
    "composer": "Glenn Miller",
    "composer_death_year": 1944,
    "authors": [
        {"name": "Glenn Miller", "roles": ["composer"], "death_year": 1944},
        {"name": "Mitchell Parish", "roles": ["lyricist"], "death_year": 1993},
    ],
    "latest_author_death_year": 1993,
    "public_domain": False,
    "original_year": 1939,
}


@pytest.fixture
def run(runs):
    return make_run(
        runs,
        [
            cue(1, "Moonlight Serenade", enrichment=dict(COMPOSER)),
            cue(2, "Other Song"),
        ],
    )


def edit(page, track, field, value, key="Enter"):
    """Double-click a track's field, type `value` and press `key`."""
    row = page.locator("#tracks-body tr:not(.cue-detail)", has_text=track)
    row.locator(f'td[data-field="{field}"]').dblclick()
    page.locator("input.cell-edit").fill(value)
    page.locator("input.cell-edit").press(key)


def edit_and_save(page, track, field, value):
    with page.expect_response(
        lambda r: r.request.method == "POST" and "/results/" in r.url
    ):
        edit(page, track, field, value)


@pytest.mark.parametrize(
    "field, value, stored",
    [
        # The row is the work: its title is the work's, not a recording's.
        ("title", "Moonlight Serenade (1939)", lambda c: c["enrichment"]["work_title"]),
        ("artist", "Glenn Miller Orchestra", lambda c: c["artist"]),
        ("album", "The Best Of", lambda c: c["album"]),
        ("date", "1938", lambda c: c["enrichment"]["original_year"]),
    ],
)
def test_an_edited_field_is_saved(page, run, field, value, stored):
    open_run(page)

    edit_and_save(page, "Moonlight Serenade", field, value)

    expect(page.locator(f'#tracks-body td[data-field="{field}"]').first).to_have_text(
        value
    )
    assert str(stored(saved(run)["cues"][0])) == value


def test_a_hand_edited_composer_drops_the_life_dates_found_before(page, run):
    """They were someone else's; the lyricist found before stays, and their
    death in 1993 keeps the work protected, which the page shows at once."""
    open_run(page)

    edit_and_save(page, "Moonlight Serenade", "composer", "Someone Else")

    enrichment = saved(run)["cues"][0]["enrichment"]
    assert enrichment["composer"] == "Someone Else"
    assert enrichment["composer_death_year"] is None
    assert enrichment["public_domain"] is False
    names = [a["name"] for a in enrichment["authors"]]
    assert names == ["Someone Else", "Mitchell Parish"]
    row = page.locator("#tracks-body tr", has_text="Moonlight Serenade")
    expect(row.locator(".rights-pill")).to_have_text("Protected")


def test_a_hand_edited_composer_no_longer_says_how_one_was_found(page, runs):
    """That was how the lookup found the other one."""
    enrichment = {**COMPOSER, "composer_match": "recording"}
    run = make_run(runs, [cue(1, "Moonlight Serenade", enrichment=enrichment)])
    open_run(page)

    edit_and_save(page, "Moonlight Serenade", "composer", "Someone Else")

    composer = page.locator('#tracks-body td[data-field="composer"]')
    expect(composer).to_have_attribute("title", "Double-click to edit")
    expect(composer).not_to_have_class(re.compile(r"\bcomposer-uncertain\b"))
    assert saved(run)["cues"][0]["enrichment"]["composer_match"] is None


def test_a_date_after_the_film_marks_the_track_as_later(page, runs):
    """Whether a track postdates the film follows from its date: the server
    works it out when the edit is saved, and the page shows it."""
    make_run(
        runs,
        [cue(1, "Moonlight Serenade", enrichment=dict(COMPOSER))],
        film={"title": "Film", "year": 1950},
    )
    open_run(page)
    row = page.locator("#tracks-body tr", has_text="Moonlight Serenade")
    expect(row).not_to_have_class(re.compile(r"\banachronistic\b"))

    edit_and_save(page, "Moonlight Serenade", "date", "1975")

    expect(row).to_have_class(re.compile(r"\banachronistic\b"))


def test_escape_keeps_the_value(page, run):
    open_run(page)

    edit(page, "Moonlight Serenade", "title", "Typo", key="Escape")

    expect(page.locator("input.cell-edit")).to_have_count(0)
    expect(page.locator("#tracks-body")).to_contain_text("Moonlight Serenade")
    assert saved(run)["cues"][0]["title"] == "Moonlight Serenade"


COVER = {
    "provider": "acrcloud",
    "title": "It Had to Be You",
    "artist": "Infinity Zan",
    "isrc": "QZ1",
    "release_year": 2017,
    "score": 100.0,
    "windows": 1,
}
ORIGINAL = {
    "provider": "shazam",
    "title": "It Had to Be You",
    "artist": "Harry Connick, Jr.",
    "isrc": "USSM18900491",
    "release_year": 1989,
    "score": None,
    "windows": 2,
}


@pytest.fixture
def covers(runs):
    """Two segments identified as a cover, the original among the songs the
    providers found in them."""
    return make_run(
        runs,
        [
            cue(
                n,
                "It Had to Be You",
                artist="Infinity Zan",
                isrc="QZ1",
                alternatives=[dict(COVER), dict(ORIGINAL)],
            )
            for n in (1, 2)
        ],
    )


def song_choice(page, row):
    """Open the song choice of the Timeline's row `row` (from 0)."""
    page.locator('.results-tab[data-view="timeline"]').click()
    page.locator("#results-body tr").nth(row).locator(".song-choose-btn").click()
    return page.locator("#song-choose")


def test_choosing_another_song_for_a_segment(page, covers, fakes):
    """Among those the providers found; only that segment takes it, and its
    composer is looked up again."""
    fakes.composers["USSM18900491"] = {"composer": "Isham Jones"}
    open_run(page)

    dialog = song_choice(page, 0)
    expect(dialog.locator(".sc-song.current")).to_contain_text("Infinity Zan")
    original = dialog.locator(".sc-song", has_text="Harry Connick, Jr.")
    expect(original).to_contain_text("in 2 windows")
    with page.expect_response(lambda r: r.url.endswith("/song")):
        original.locator(".sc-use").click()

    expect(dialog).to_be_hidden()
    rows = page.locator("#results-body tr")
    expect(rows.nth(0)).to_contain_text("Harry Connick, Jr.")
    expect(rows.nth(1)).to_contain_text("Infinity Zan")
    first, second = saved(covers)["cues"]
    assert (first["artist"], first["enrichment"]["composer"]) == (
        "Harry Connick, Jr.",
        "Isham Jones",
    )
    assert second["artist"] == "Infinity Zan"


def test_typing_in_a_song_none_of_the_providers_found(page, covers):
    open_run(page)

    dialog = song_choice(page, 0)
    dialog.locator("#sc-title").fill("It Had to Be You")
    dialog.locator("#sc-artist").fill("Frank Sinatra")
    with page.expect_response(lambda r: r.url.endswith("/song")):
        dialog.get_by_role("button", name="Use typed song").click()

    expect(page.locator("#results-body tr").nth(0)).to_contain_text("Frank Sinatra")
    first = saved(covers)["cues"][0]
    assert (first["artist"], first["isrc"]) == ("Frank Sinatra", None)


def test_removing_a_track(page, run):
    open_run(page)
    row = page.locator("#tracks-body tr", has_text="Moonlight Serenade")

    with page.expect_response(
        lambda r: r.request.method == "POST" and "/results/" in r.url
    ):
        row.hover()
        row.locator(".track-remove").click()

    expect(page.locator("#tracks-body")).not_to_contain_text("Moonlight Serenade")
    assert [c["title"] for c in saved(run)["cues"]] == ["Other Song"]


def test_looking_up_again_a_composer_whose_lookup_failed(page, runs, fakes):
    """MusicBrainz was busy: a later try, from the work's details, finds the
    composer, and they stay open. The other work whose lookup failed isn't
    looked up with it."""
    busy = {"lookup_error": "MusicBrainz is busy (HTTP 503), also after 3 retries."}
    run = make_run(
        runs,
        [
            cue(1, "First Song", isrc="X1", enrichment=busy),
            cue(2, "Second Song", isrc="X2", enrichment=busy),
        ],
    )
    open_run(page)
    fakes.composers.update(X1={"composer": "Found Now"}, X2={"composer": "Not Asked"})

    def row(title):
        return page.locator("#tracks-body tr:not(.cue-detail)", has_text=title)

    def details(title):
        return row(title).locator("xpath=following-sibling::tr[1]")

    row("First Song").locator(".vote-toggle").click()
    with page.expect_response(lambda r: r.url.endswith("/lookups")):
        details("First Song").get_by_role("button", name="Retry").click()

    expect(row("First Song").locator('td[data-field="composer"]')).to_have_text(
        "Found Now"
    )
    expect(details("First Song")).to_be_visible()
    expect(details("First Song")).to_contain_text("ISRC X1")
    row("Second Song").locator(".vote-toggle").click()
    expect(details("Second Song").get_by_role("button", name="Retry")).to_be_enabled()
    assert [c["enrichment"] for c in saved(run)["cues"]] == [
        {"composer": "Found Now"},
        busy,
    ]
