"""The page as it opens."""

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.browser


def test_page_opens_ready_for_a_file(page, fakes):
    page.goto("/")

    expect(page.locator("#drop-zone")).to_be_visible()
    expect(page.locator("#history-panel")).to_be_hidden()  # no runs yet
    expect(page.locator("#results-view")).to_be_hidden()


def menu_opens(page, locator):
    """Whether right-clicking there leaves the browser its menu (Save as, …)."""
    page.evaluate(
        "addEventListener('contextmenu', e => window.menuOpens = !e.defaultPrevented)"
    )
    locator.click(button="right")
    return page.evaluate("window.menuOpens")


def test_right_clicking_the_page_opens_no_menu(page, fakes):
    page.goto("/")

    assert not menu_opens(page, page.locator("h1"))


def test_right_clicking_a_text_field_keeps_its_menu(page, fakes):
    """For pasting an API key, say."""
    page.goto("/")
    page.locator("#settings-panel > summary").click()
    page.locator("#api-keys > summary").click()

    assert menu_opens(page, page.locator('input[data-key="audd_api_token"]'))


def test_right_clicking_selected_text_keeps_its_menu(page, fakes):
    """For copying it; the rest of the page still opens none."""
    page.goto("/")
    page.locator("h1").select_text()

    assert menu_opens(page, page.locator("h1"))
    assert not menu_opens(page, page.locator("#drop-zone"))


def test_right_clicking_a_selected_picture_opens_no_menu(page, fakes):
    """As after Select All: its menu would offer Save image as."""
    page.goto("/")
    page.locator("body").select_text()

    assert not menu_opens(page, page.locator('img[alt="TMDB"]'))


RELEASE_PAGE = "https://github.com/simifilm/SoundtrackID/releases/tag/v0.10.0"


def open_app(page, version, status=200):
    """The page in the desktop app of that version, GitHub's latest being 0.10.0;
    returns the requests GitHub got, once it answered or none is to come."""
    page.add_init_script(
        f"window.__TAURI__ = {{ app: {{ getVersion: async () => '{version}' }} }}"
    )
    requests = []

    def latest_release(route):
        requests.append(route.request.url)
        release = {"tag_name": "v0.10.0", "html_url": RELEASE_PAGE}
        route.fulfill(status=status, json=release)

    page.route("https://api.github.com/**", latest_release)
    page.goto("/")
    page.wait_for_load_state("networkidle")
    return requests


def test_a_newer_release_is_offered_at_the_start(page, fakes):
    open_app(page, "0.9.0")

    popup = page.locator("#update-available")
    expect(popup).to_contain_text("SoundtrackID 0.10.0 is available. You have 0.9.0.")
    popup.get_by_role("button", name="Later").click()
    expect(popup).to_be_hidden()


def test_the_offered_release_opens_its_download_page(page, fakes):
    page.route(RELEASE_PAGE, lambda route: route.fulfill(body="the release"))
    open_app(page, "0.9.0")

    page.get_by_role("button", name="Open download page").click()

    expect(page).to_have_url(RELEASE_PAGE)


@pytest.mark.parametrize("version", ["0.10.0", "0.11.0"])
def test_no_release_is_offered_when_up_to_date(page, fakes, version):
    assert open_app(page, version)

    expect(page.locator("#update-available")).to_be_hidden()


def test_a_failed_update_check_shows_nothing(page, fakes):
    assert open_app(page, "0.9.0", status=403)  # GitHub's limit of requests

    expect(page.locator("#update-available")).to_be_hidden()


def test_a_test_build_does_not_check_for_an_update(page, fakes):
    assert not open_app(page, "0.1.0")

    expect(page.locator("#update-available")).to_be_hidden()
