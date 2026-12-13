"""Phone menu, keyboard access, no-JS parity, stable anchors and fetch errors."""
import os
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

playwright = pytest.importorskip('playwright.sync_api')
ROOT = Path(__file__).resolve().parents[1]
PRIMARY = ['Leaderboard', 'Missions', 'Compare', 'Charts', 'Domains', 'Run', 'About']


@pytest.fixture(scope='module')
def base():
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(ROOT / 'site')))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}/'
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def browser():
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(args=os.environ.get('ARENA_STUDIO_BROWSER_ARGS', '').split())
        yield browser
        browser.close()


@pytest.mark.parametrize('width', [390, 720])
def test_phone_menu_keyboard_focus_escape_and_link(base, browser, width):
    page = browser.new_page(viewport={'width': width, 'height': 1000})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(base, wait_until='networkidle')
    menu = page.get_by_role('button', name='Menu', exact=True)
    nav = page.get_by_role('navigation', name='Primary', exact=True, include_hidden=True)
    assert menu.is_visible()
    assert menu.get_attribute('aria-controls') == nav.get_attribute('id')
    assert menu.get_attribute('aria-expanded') == 'false'
    assert not nav.is_visible()
    menu.focus()
    page.keyboard.press('Enter')
    assert menu.get_attribute('aria-expanded') == 'true'
    assert nav.is_visible()
    assert nav.locator(':scope > a').all_text_contents() == PRIMARY
    assert page.evaluate("document.activeElement.textContent") == 'Leaderboard'
    assert page.locator('.hero').evaluate('node => node.inert')
    nav.locator('summary').focus()
    page.keyboard.press('Enter')
    assert nav.get_by_role('link', name='Methodology', exact=True).is_visible()
    for _ in range(40):
        page.keyboard.press('Tab')
        assert page.evaluate("document.querySelector('.site-nav').contains(document.activeElement)")
    for _ in range(40):
        page.keyboard.press('Shift+Tab')
        assert page.evaluate("document.querySelector('.site-nav').contains(document.activeElement)")
    page.keyboard.press('Escape')
    assert menu.get_attribute('aria-expanded') == 'false'
    assert menu.evaluate('node => node === document.activeElement')
    assert not page.locator('.hero').evaluate('node => node.inert')
    menu.click()
    menu.click()
    assert not nav.is_visible()
    menu.click()
    nav.locator('summary').click()
    nav.get_by_role('link', name='Compare', exact=True).click()
    assert page.url == base + 'compare.html'
    page.get_by_role('link', name='Matchups archive').click()
    assert page.url == base + 'matchups.html'
    assert page.locator('#matchups article').count() == 132
    assert not page.get_by_role('navigation', name='Primary', exact=True).is_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    assert not errors
    page.close()


@pytest.mark.parametrize('javascript', [False, True])
@pytest.mark.parametrize('path', ['', 'blog/', 'tasks/vented_plate/', 'opportunity-matrix.html', 'explorer.html'])
def test_same_header_and_more_on_root_blog_and_generated_pages(base, browser, javascript, path):
    page = browser.new_page(java_script_enabled=javascript, viewport={'width': 1440, 'height': 1000})
    page.goto(base + path, wait_until='networkidle')
    nav = page.get_by_role('navigation', name='Primary', exact=True)
    assert nav.locator(':scope > a').all_text_contents() == PRIMARY
    assert not page.get_by_role('button', name='Menu', exact=True).is_visible()
    boxes = nav.locator(':scope > a').evaluate_all('nodes => nodes.map(n => n.getBoundingClientRect().top)')
    assert max(boxes) - min(boxes) < 2
    more = nav.locator('summary')
    more.focus()
    page.keyboard.press('Enter')
    methodology = nav.get_by_role('link', name='Methodology', exact=True)
    assert methodology.is_visible()
    assert methodology.get_attribute('href').endswith('index.html#methodology')
    nav.get_by_role('link', name='Landscape', exact=True).click()
    assert page.url == base + 'landscape.html'
    if javascript:
        page.get_by_role('navigation', name='Primary', exact=True).locator('summary').click()
        page.keyboard.press('Escape')
        assert page.locator('.site-nav-more').get_attribute('open') is None
        theme = page.get_by_role('button', name='Toggle light / dark')
        previous = page.locator('html').get_attribute('data-theme')
        theme.click()
        assert page.locator('html').get_attribute('data-theme') != previous
    page.close()


def test_no_javascript_phone_navigation_is_visible_and_usable(base, browser):
    page = browser.new_page(java_script_enabled=False, viewport={'width': 390, 'height': 1000})
    page.goto(base)
    nav = page.get_by_role('navigation', name='Primary', exact=True)
    assert nav.is_visible()
    assert not page.get_by_role('button', name='Menu', exact=True).is_visible()
    nav.locator('summary').click()
    nav.get_by_role('link', name='Landscape', exact=True).click()
    assert page.url == base + 'landscape.html'
    page.close()


@pytest.mark.parametrize('hash_name', ['landscape', 'methodology', 'about'])
def test_legacy_hash_stays_aligned_after_delayed_hydration(base, browser, hash_name):
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})

    def delay(route):
        time.sleep(0.25)
        route.continue_()
    page.route('**/data/leaderboard.json', delay)
    page.route('**/data/findings.json', delay)
    page.goto(base + '#' + hash_name, wait_until='networkidle')
    page.wait_for_function("""id => {
      const target = document.getElementById(id).getBoundingClientRect();
      const header = document.querySelector('.site-nav').getBoundingClientRect();
      const remaining = document.documentElement.scrollHeight - (scrollY + target.top);
      const expected = Math.max(header.bottom + 12, innerHeight - remaining);
      return Math.abs(target.top - expected) <= 2;
    }""", arg=hash_name)
    if hash_name != 'landscape':
        assert page.locator('#' + hash_name + ' > details').get_attribute('open') is not None
    page.close()


@pytest.mark.parametrize('path, selector', [('', '#leaderboard-teaser tbody tr'), ('leaderboard.html', '#lb-container .lb-primary'), ('tasks.html', '#task-grid .task')])
def test_fetch_failure_is_visible_without_destroying_static_results(base, browser, path, selector):
    page = browser.new_page()
    page.route('**/data/leaderboard.json', lambda route: route.fulfill(status=503, body='unavailable'))
    page.goto(base + path, wait_until='networkidle')
    status = page.get_by_role('status')
    assert status.is_visible()
    assert 'Showing the last published snapshot' in status.inner_text()
    assert page.locator(selector).count() > 0
    assert page.locator(selector).first.is_visible()
    page.close()


def test_phone_menu_does_not_wait_for_chart_library_loading(base, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 1000})
    pending = []
    page.route('**/chart.umd.min.js', lambda route: pending.append(route))
    try:
        page.goto(base + 'landscape.html', wait_until='commit')
        page.locator('script[src*="chart.umd.min.js"]').wait_for(state='attached', timeout=5000)
        menu = page.get_by_role('button', name='Menu', exact=True)
        menu.wait_for(state='visible', timeout=3000)
        assert pending, 'Chart.js must still be blocked for this regression control'
        assert page.evaluate('document.readyState') == 'loading'
        menu.click()
        assert menu.get_attribute('aria-expanded') == 'true'
        page.keyboard.press('Escape')
        assert menu.get_attribute('aria-expanded') == 'false'
        assert menu.evaluate('node => node === document.activeElement')
    finally:
        for route in pending:
            route.abort()
        page.close()


def test_profile_track_samples_and_catalog_navigation(base, browser):
    page = browser.new_page(viewport={'width': 375, 'height': 850})
    # The primary chart must not depend on the optional third-party library.
    page.route("https://**/*", lambda route: route.abort())
    page.goto(base+"charts.html")
    page.locator("#radar-plot svg").wait_for(timeout=6000)
    assert page.locator("#radar-controls select").count() == 2
    assert "Public Task Corpus" not in page.inner_text("#radar-data")
    assert "Limited evidence" in page.inner_text("#radar-data")
    page.locator("#radar-data summary").first.click()
    assert "infrastructure errors" in page.inner_text("#radar-data")
    assert "seed" in page.inner_text("#radar-data")
    page.uncheck("#radar-controls input")
    assert "Coverage differs" in page.inner_text("#radar-info")
    page.click("button[data-track=perception]")
    assert "PERCEPTION" in page.inner_text("#radar-info")
    page.click("a[href='arena.html']")
    assert page.locator("#arena-runs").is_visible()
    page.click("a[href='matchups.html']")
    page.fill("#match-query","nonexistent-archive-tag")
    assert not page.locator("#matchup-results article:visible").count()
    page.fill("#match-query","")
    assert page.locator("#matchup-results article:visible").count()>0
    page.goto(base+"domains.html")
    page.fill("#domain-search","PCB")
    page.select_option("#domain-stage","scored")
    assert page.locator(".mb-domain-entries a[href*='tasks/']:visible").count()>0
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.close()


def test_illustrated_discovery_and_demo_sources(base,browser):
    page=browser.new_page(viewport={'width': 1280,'height': 840})
    page.goto(base+"grand-challenges.html")
    assert page.locator(".gc-grid .mbx-card-art img").count()==12
    assert page.locator(".mbx-screening video source").get_attribute("src").endswith("flood.mp4")
    page.goto(base+"pcb.html")
    assert page.locator("video source").get_attribute("src").endswith("duet.mp4")
    page.click("button[data-route='1']")
    page.check("#moved")
    assert "conflict" in page.inner_text("#clearance")
    page.click("button[data-route='2']")
    assert "Clear" in page.inner_text("#clearance")
    page.close()


def test_offline_measurements_and_mobile_context_switch(browser, base):
    page = browser.new_page(viewport={"width": 320, "height": 800})
    paths = []

    def local_only(route):
        paths.append(route.request.url)
        if route.request.url.startswith(base):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", local_only)
    page.goto(base + "explorer.html")
    page.wait_for_selector("#context-switch button")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(base + "inspect.html#vented_plate")
    page.wait_for_selector("#mb-inspect-detail .mb-metric")
    assert "Vented Plate" in page.inner_text("#mb-inspect-detail")
    page.goto(base + "charts.html")
    page.click(".legacy summary")
    page.wait_for_selector("#family-heatmap table")
    assert page.is_visible("#chart-offline")
    assert not page.is_visible("#chart-efficiency")
    assert not any(path.endswith(".stl") for path in paths)
    page.close()


def test_studio_phase_labels_preserve_engineering_names(browser, base):
    page = browser.new_page()
    page.goto(base + "compare.html?mission=wall_mount_gateway_strain_relief")
    page.locator("#marks button").first.wait_for()
    buttons = page.locator("#marks button")
    assert buttons.all_text_contents() == [
        "1. Geometry COTS", "2. ECAD KiCad", "3. FEA Structural", "4. Baffle BOM"
    ]
    for button in buttons.all():
        button.click()
        assert page.locator(".mbx-phase").all_text_contents() == [button.inner_text()] * 2
    page.close()


@pytest.mark.parametrize("width,touch", [(375, True), (1440, False)])
def test_crossing_tradeoff_and_unscored_replay_path(browser, base, width, touch):
    """Exercise the walkthrough controls and disclosures, not human comprehension."""
    page = browser.new_page(
        viewport={"width": width, "height": 900}, has_touch=touch, reduced_motion="reduce"
    )
    page.route("https://**/*", lambda route: route.abort())

    def activate(selector):
        node = page.locator(selector)
        if touch:
            node.tap()
        else:
            node.focus()
            page.keyboard.press("Enter")

    page.goto(base + "grand-challenges.html")
    assert "no measured runs" in page.inner_text(".gc-intro")
    assert "High bank is open" in page.inner_text("#gc-result")
    if touch:
        page.tap("#gc-animal")
        page.select_option("#gc-animal", label="Tall")
    else:
        page.locator("#gc-water").focus()
        page.keyboard.press("Home")
        assert "Low bank is open" in page.inner_text("#gc-result")
        page.keyboard.press("ArrowRight")
        page.locator("#gc-animal").focus()
        page.keyboard.press("ArrowDown")
    assert "Low bank is flooded. High bank lacks headroom." in page.inner_text("#gc-result")
    activate("#two_way_crossing details:first-of-type summary")
    assert "a failure" in page.inner_text("#two_way_crossing details[open]")
    activate('#two_way_crossing a[href*="replays/"]')
    page.locator(".assessment").wait_for()
    assert "Unscored" in page.inner_text(".assessment")
    assert "synthetic" in page.inner_text(".reason")
    activate("#read-stories")
    page.locator("#transcript .stories").first.wait_for()
    assert "Two-Way Crossing" in page.inner_text("#transcript")
    activate('a.brand[href="../grand-challenges.html"]')
    page.locator("#crossing-lab").wait_for()
    assert page.url == base + "grand-challenges.html"
    page.close()
