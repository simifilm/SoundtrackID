"""How the results show: dates, rights, works and text from outside sources."""

import re

import pytest
from playwright.sync_api import expect

from tests.ui.helpers import cue, make_run, open_run

pytestmark = pytest.mark.browser

ANACHRONISTIC = re.compile(r"\banachronistic\b")


def test_matches_released_after_the_film_are_marked_and_can_be_hidden(page, runs):
    """More than 3 years after the film: likely a later work, not the score."""
    make_run(
        runs,
        [
            cue(1, "Old Song", release_year=1939),
            cue(2, "Later Song", release_year=2020),
        ],
        film={"title": "Film", "year": 1950},
    )
    open_run(page)
    later = page.locator("#tracks-body tr", has_text="Later Song")
    old = page.locator("#tracks-body tr", has_text="Old Song")
    expect(later).to_have_class(ANACHRONISTIC)
    expect(old).not_to_have_class(ANACHRONISTIC)

    page.locator("#opt-hide-anachronism").check()

    expect(page.locator("#anachronism-toggle-label")).to_have_text(
        "Hide 1 temporally implausible match"
    )
    expect(later).to_be_hidden()
    expect(old).to_be_visible()
    page.locator('.results-tab[data-view="timeline"]').click()
    expect(page.locator("#results-body tr", has_text="Later Song")).to_be_hidden()


def test_a_track_shows_its_authorship_and_copyright(page, runs):
    authors = [
        {"name": "Glenn Miller", "roles": ["composer"], "death_year": 1944},
    ]
    enrichment = {
        "composer": "Glenn Miller",
        "authors": authors,
        "latest_author_death_year": 1944,
        "public_domain": True,
    }
    make_run(runs, [cue(1, "Moonlight Serenade", enrichment=enrichment)])
    open_run(page)
    detail = page.locator("#tracks-body tr.cue-detail")
    expect(detail).to_be_hidden()

    page.locator("#tracks-body .rights-pill").click()

    expect(detail).to_contain_text("Glenn Miller")
    expect(detail).to_contain_text("d. 1944")
    expect(detail).to_contain_text("Public domain since 2015.")


NIGHT_AND_DAY = {
    "composer": "Cole Porter",
    "work_title": "Night and Day",
    "work_url": "https://musicbrainz.org/work/5c66c8da-85bb-3ecb-8f3f-18bdc7c469f0",
    "iswcs": ["T-070.152.461-9"],
    "authors": [{"name": "Cole Porter", "roles": ["composer"], "death_year": 1964}],
}


def test_the_recordings_of_a_work_are_one_row(page, runs):
    """Versions under another title and covers: the work found for them makes
    them one; their artists, which differ, are listed, each recording in the
    details."""
    recording_page = "https://www.wikidata.org/wiki/Q108874415"
    enrichment = {**NIGHT_AND_DAY, "isrc_wikidata": {"X1": recording_page}}
    found = {"isrc": "X1", "enrichment": enrichment}
    cover = {"album": "Songs", "isrc": "X2", "enrichment": dict(NIGHT_AND_DAY)}
    make_run(
        runs,
        [
            cue(1, "Night And Day (Album Version)", artist="Kevin Kline", **found),
            # No ISRC: one with the first by its title and artist, spelled
            # differently.
            cue(2, "Night and Day", artist="Kevin Kline."),
            cue(3, "Night and Day", artist="Frank Sinatra", **cover),
            cue(4, "Sally", artist="Gracie Fields"),
        ],
    )
    open_run(page)

    rows = page.locator("#tracks-body tr:not(.cue-detail)")
    expect(rows).to_have_count(2)
    work = rows.filter(has_text="Night and Day")
    expect(work.locator('td[data-field="title"]')).to_have_text("Night and Day")
    artists = work.locator('td[data-field="artist"]')
    expect(artists).to_have_text("Kevin Kline, Frank Sinatra")
    expect(artists).not_to_have_class(re.compile(r"\beditable\b"))
    # One has an album, the others none: Sinatra's isn't the work's to edit.
    album = work.locator('td[data-field="album"]')
    expect(album).to_have_text("Songs")
    expect(album).not_to_have_class(re.compile(r"\beditable\b"))
    # Without a work found, the row is its recordings by title and artist.
    sally = rows.filter(has_text="Sally").locator(".title-text")
    expect(sally).to_have_class(re.compile(r"\bwork-unconfirmed\b"))

    work.locator(".vote-toggle").click()

    detail = page.locator("#tracks-body tr.cue-detail").first
    expect(detail).to_contain_text("ISWC T-070.152.461-9")
    expect(detail.locator(".recording-line")).to_have_text(
        [
            "Night And Day (Album Version) – Kevin Kline ISRC X1",
            "Night and Day – Kevin Kline.",
            "Night and Day – Frank Sinatra Songs · ISRC X2",
        ]
    )
    # The ISRC Wikidata has links to its recording there; the others don't.
    link = detail.locator(".recording-line a")
    expect(link).to_have_text("ISRC X1")
    expect(link).to_have_attribute("href", recording_page)


def test_a_works_one_recording_is_listed_for_its_isrc(page, runs):
    """Only when it has one: otherwise the row shows all there is."""
    recording_page = "https://www.wikidata.org/wiki/Q108874415"
    enrichment = {"isrc_wikidata": {"X1": recording_page}}
    make_run(
        runs,
        [
            cue(1, "With ISRC", album="Hits", isrc="X1", enrichment=enrichment),
            cue(2, "Without"),
        ],
    )
    open_run(page)
    rows = page.locator("#tracks-body tr:not(.cue-detail)")
    expect(rows.filter(has_text="Without").locator(".vote-toggle")).to_have_count(0)

    rows.filter(has_text="With ISRC").locator(".vote-toggle").click()

    line = page.locator("#tracks-body tr.cue-detail .recording-line")
    expect(line).to_have_text("With ISRC – Artist Hits · ISRC X1")
    expect(line.locator("a")).to_have_attribute("href", recording_page)


@pytest.mark.parametrize(
    "match, how",
    [
        ("isrc", ""),
        (
            "recording",
            "Found by title and performer, not by ISRC: medium confidence. ",
        ),
        ("work", "Found by work title, not by ISRC: medium confidence. "),
        ("search", "Found by Wikidata search, not by ISRC: low confidence. "),
    ],
)
def test_a_composer_not_found_by_isrc_says_how(page, runs, match, how):
    """In grey italics, which the tooltip explains."""
    enrichment = {"composer": "Cole Porter", "composer_match": match}
    make_run(runs, [cue(1, "Night and Day", enrichment=enrichment)])

    open_run(page)

    composer = page.locator('#tracks-body td[data-field="composer"]')
    expect(composer).to_have_attribute("title", f"{how}Double-click to edit")
    uncertain = re.compile(r"\bcomposer-uncertain\b")
    if how:
        expect(composer).to_have_class(uncertain)
    else:
        expect(composer).not_to_have_class(uncertain)


def test_a_failed_composer_lookup_says_why(page, runs):
    """Told from finding nothing: MusicBrainz was busy, say, and looking it up
    again, with the Retry in its details, may find it."""
    why = (
        "MusicBrainz is busy (HTTP 503), also after 3 retries. Look it up again "
        "later. This doesn't mean MusicBrainz lacks the song."
    )
    busy = {"lookup_error": why, "retry": True}
    make_run(runs, [cue(1, "Song", isrc="X1", enrichment=busy)])
    open_run(page)
    composer = page.locator('#tracks-body td[data-field="composer"]')
    expect(composer).to_have_text("Lookup failed")
    expect(composer.locator(".lookup-failed")).to_have_attribute("title", why)

    page.locator("#tracks-body .vote-toggle").click()

    details = page.locator("#tracks-body tr.cue-detail")
    expect(details).to_contain_text(f"Composer lookup failed{why}Retry")
    expect(details.get_by_role("button", name="Retry")).to_be_visible()


def test_no_retry_where_looking_up_again_wont_help(page, runs):
    """MusicBrainz refused the request: it would again."""
    why = "MusicBrainz refused the request (HTTP 400). Looking it up again won't help."
    refused = {"lookup_error": why, "retry": False}
    make_run(runs, [cue(1, "Song", isrc="X1", enrichment=refused)])
    open_run(page)

    page.locator("#tracks-body .vote-toggle").click()

    details = page.locator("#tracks-body tr.cue-detail")
    expect(details).to_contain_text(why)
    expect(details.get_by_role("button")).to_have_count(0)


def test_a_composer_not_found_is_told_from_one_never_looked_up(page, runs):
    """Never looked up: in a run from before the lookup, say."""
    make_run(
        runs,
        [cue(1, "Unknown", enrichment={"not_found": True}), cue(2, "Not Looked Up")],
    )
    open_run(page)

    def composer(title):
        row = page.locator("#tracks-body tr", has_text=title)
        return row.locator('td[data-field="composer"]')

    expect(composer("Unknown")).to_have_text("Not found")
    expect(composer("Unknown").locator(".lookup-none")).to_have_attribute(
        "title",
        "MusicBrainz and Wikidata know no composer of this song. "
        "Double-click to enter one.",
    )
    expect(composer("Unknown").get_by_role("button")).to_have_count(0)
    expect(composer("Not Looked Up")).to_have_text("")


def test_text_from_providers_is_shown_as_text_not_as_html(page, runs):
    """Provider, MusicBrainz and Wikidata data is open to anyone's edits."""
    title = '<img src=x onerror="window.injected = true">'
    make_run(runs, [cue(1, title, youtube_link="javascript:window.injected=true")])

    open_run(page)

    expect(page.locator('#tracks-body td[data-field="title"]')).to_have_text(title)
    expect(page.locator("#tracks-body img")).to_have_count(0)
    expect(page.locator("#tracks-body a.track-link")).to_have_count(0)
    assert page.evaluate("window.injected") is None
