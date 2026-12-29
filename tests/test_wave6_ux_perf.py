import pathlib


def test_plan_limit_check_uses_cache_after_first_lookup(monkeypatch):
    from api.routes import website_builder as wb

    # Isolate cache state for this test.
    wb._plan_limit_cache.clear()

    calls = {"plan": 0, "count": 0}

    def fake_fetchone(sql, params=()):
        if "SELECT plan FROM users" in sql:
            calls["plan"] += 1
            return {"plan": "free"}
        if "SELECT COUNT(*) AS cnt FROM websites" in sql:
            calls["count"] += 1
            return {"cnt": 0}
        raise AssertionError(f"Unexpected query: {sql}")

    monkeypatch.setattr(wb.db, "fetchone", fake_fetchone)

    wb._check_plan_limits("user-cache-test", needs_cart=False)
    wb._check_plan_limits("user-cache-test", needs_cart=False)

    # First call loads plan + count; second call should be served from cache.
    assert calls["plan"] == 1
    assert calls["count"] == 1


def test_dashboard_apifetch_has_abort_timeout_and_toast_message():
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    js = (repo_root / "frontend" / "dashboard.js").read_text(encoding="utf-8")

    assert "AbortController" in js
    assert "ctrl.abort()" in js
    assert "Request timed out. Please try again." in js
    assert "Network error. Please check your connection and retry." in js


def test_hero_editor_preserves_layout_and_supports_gradients():
        import pytest

        playwright = pytest.importorskip("playwright.sync_api")
        root = pathlib.Path(__file__).resolve().parents[1]
        source = (root / "frontend/dashboard.js").read_text(encoding="utf-8").replace("\ninit();", "\n", 1)
        with playwright.sync_playwright() as runtime:
                if not pathlib.Path(runtime.chromium.executable_path).is_file():
                        pytest.skip("Playwright Chromium is not installed")
                browser = runtime.chromium.launch(headless=True, args=["--no-sandbox"])
                try:
                        page = browser.new_page(viewport={"width": 1200, "height": 800})
                        page.route("https://dashboard.test/", lambda route: route.fulfill(content_type="text/html", body="""
                            <div id="secEditorTitle"></div><div id="secList"></div><div id="secEditor">
                            <div id="secEditorFields"></div></div><div id="stagingStatusBar"></div>
                            <iframe id="stagingIframe"></iframe>
                        """))
                        page.goto("https://dashboard.test/")
                        page.evaluate("localStorage.setItem('wb_token', 'test')")
                        page.add_script_tag(content=source)
                        page.evaluate("""() => {
                            document.getElementById('secEditorFields').style.width = '320px';
                            const doc = document.getElementById('stagingIframe').contentDocument;
                            doc.open(); doc.write(`<!doctype html><html><head><style>
                                #hero { background: linear-gradient(135deg, #7c3aed 0%, #4f46e5 100%); text-align:center;
                                    display:flex; flex-direction:column; justify-content:center; height:300px; }
                                #hero > div { background: #123456; }
                              </style></head><body><section id="hero" data-wb-bg-speed-ms="1000"><h1>Example</h1><p>Welcome to our site</p>
                                <div><a href="#contact">Contact</a></div></section></body></html>`); doc.close();
                            stagingSections = [{el: doc.body, baseLabel: 'Header'}, {el: doc.getElementById('hero'), baseLabel: 'Hero'}];
                            loadExistingBgImages = () => {};
                            _renderSecList = () => {};
                            toast = () => {};
                            openSecEditor(1);
                        }""")
                        page.wait_for_selector("#secBgGradient", state="attached")
                        assert page.locator("#secBgFill").input_value() == "gradient"
                        assert "linear-gradient" in page.locator("#secBgGradient").input_value()
                        assert page.locator("#secBgGradientColor1").input_value() == "#7c3aed"
                        assert page.locator("#secBgGradientColor2").input_value() == "#4f46e5"
                        assert page.locator("#secBgGradientAngle").input_value() == "135"
                        assert page.locator("#secBgGradientStop1").input_value() == "0"
                        assert page.locator("#secBgGradientStop2").input_value() == "100"
                        before = page.evaluate("""() => { const hero = document.getElementById('stagingIframe').contentDocument.getElementById('hero');
                            const style = hero.ownerDocument.defaultView.getComputedStyle(hero);
                            return [style.backgroundImage, style.textAlign, style.justifyContent]; }""")
                        page.evaluate("applySecEdits()")
                        after = page.evaluate("""() => { const hero = document.getElementById('stagingIframe').contentDocument.getElementById('hero');
                            const style = hero.ownerDocument.defaultView.getComputedStyle(hero);
                            return [style.backgroundImage, style.textAlign, style.justifyContent]; }""")
                        assert after == before
                        assert page.evaluate("!_isBgPanelDirty(document.getElementById('secEditorFields'))")
                        page.locator("#secBgGradientColor1").fill("#008877")
                        page.locator("#secBgGradientAngle").fill("45")
                        page.locator("#secBgGradientStop1").fill("15")
                        page.locator("#secBgGradientStopRange2").fill("85")
                        assert page.locator("#secBgGradientStop2").input_value() == "85"
                        page.locator("#secBgGradientStop1").fill("101")
                        assert page.evaluate("applySecEdits()") is False
                        assert page.locator("#secBgGradientStop1").evaluate("element => element.validity.rangeOverflow")
                        page.locator("#secBgGradientStop1").fill("15")
                        assert page.locator("#secBgGradientAngle").bounding_box()["x"] + page.locator("#secBgGradientAngle").bounding_box()["width"] <= page.locator("#secEditorFields").bounding_box()["x"] + 320
                        page.wait_for_function("document.getElementById('stagingIframe').contentDocument.getElementById('hero').ownerDocument.defaultView.getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('hero')).backgroundImage.includes('45deg')")
                        gradient = page.locator("#secBgGradient").input_value()
                        assert "#008877 15%" in gradient and "#4f46e5 85%" in gradient
                        page.locator("#secBgGradientPreset").select_option(label="Radial")
                        assert "radial-gradient" in page.evaluate("getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('hero')).backgroundImage")
                        assert page.locator("#secBgGradientAngleRow").is_hidden()
                        assert page.locator("#secBgGradientStop1").input_value() == "15"
                        page.evaluate("applySecEdits(); openSecEditor(1)")
                        page.wait_for_function("document.getElementById('secBgFill')?.value === 'gradient'")
                        assert "radial-gradient" in page.locator("#secBgGradient").input_value()
                        assert page.locator("#secBgGradientColor1").input_value() == "#008877"
                        assert page.locator("#secBgGradientStop1").input_value() == "15"
                        assert page.locator("#secBgGradientStop2").input_value() == "85"
                        assert page.evaluate("_parseVisualGradient('linear-gradient(red, green, blue)') === null")
                        assert page.evaluate("_parseVisualGradient('linear-gradient(rgba(0, 0, 0, 0.4), white)') === null")
                        page.locator("#secBgGradientAdvanced summary").click()
                        page.locator("#secBgGradient").fill("invalid gradient")
                        assert page.evaluate("applySecEdits()") is False
                        assert page.locator("#secBgGradient").evaluate("element => element.validity.customError")
                        page.locator("#secBgGradientPreset").select_option(label="Radial")
                        page.locator("#secBgFill").select_option("solid")
                        page.locator("#secBgOpacity").fill("0")
                        page.evaluate("previewBg(); applySecEdits()")
                        assert page.evaluate("getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('hero')).backgroundColor") == "rgba(255, 255, 255, 0)"
                        assert page.evaluate("document.getElementById('stagingIframe').contentDocument.querySelector('#hero > div').dataset.wbBg || ''") == ""
                        page.evaluate("""() => {
                            const doc = document.getElementById('stagingIframe').contentDocument;
                            const section = doc.createElement('section');
                            section.id = 'layered';
                            section.style.backgroundImage = 'linear-gradient(rgba(0,0,0,.4), rgba(0,0,0,.4)), url("https://example.test/image.jpg")';
                            section.innerHTML = '<h2>Layered background</h2>';
                            doc.body.append(section);
                            stagingSections.push({el: section, baseLabel: 'Layered'});
                            openSecEditor(2);
                        }""")
                        page.wait_for_function("document.getElementById('secBgGradient')?.value.includes('example.test')")
                        assert page.locator("#secBgFill").input_value() == "gradient"
                        assert page.locator("#secBgGradientColor1").is_disabled()
                        assert page.locator("#secBgGradientCustomNotice").is_visible()
                        page.evaluate("applySecEdits()")
                        assert page.evaluate("getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('layered')).backgroundImage.includes('example.test')")
                        page.locator("#secBgFill").select_option("solid")
                        assert page.evaluate("getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('layered')).backgroundImage") == "none"
                        page.locator("#secBgFill").select_option("image")
                        assert page.evaluate("getComputedStyle(document.getElementById('stagingIframe').contentDocument.getElementById('layered')).backgroundImage.includes('example.test')")
                finally:
                        browser.close()


def test_dashboard_lists_all_pages_and_read_only_staging_builds():
        import shutil
        import subprocess

        import pytest

        node = shutil.which("node")
        if not node:
                pytest.skip("Node.js is required for the dashboard test")
        script = r'''
const fs = require('fs');
const { JSDOM } = require('jsdom');
const source = fs.readFileSync('frontend/dashboard.js', 'utf8');
const fetchFunction = source.slice(source.indexOf('async function _fetchMyWebsites()'), source.indexOf('// ── Overview'));
const listFunction = source.slice(source.indexOf('async function loadAllSites()'), source.indexOf('// ── Build Website'));
const rowFunction = source.slice(source.indexOf('function siteRow(w)'), source.indexOf('function viewSite(id)'));
const dom = new JSDOM('<table><tbody id="allSitesBody"></tbody></table>');
const dashboard = new JSDOM(fs.readFileSync('frontend/dashboard.html', 'utf8'));
const scrollArea = dashboard.window.document.querySelector('#page-websites .sites-table-scroll');
if (!scrollArea || dashboard.window.getComputedStyle(scrollArea).overflowX !== 'auto' || scrollArea.tabIndex !== 0) throw Error('table is not scrollable');
const actions = dashboard.window.document.createElement('div');
actions.className = 'site-actions';
scrollArea.appendChild(actions);
if (dashboard.window.getComputedStyle(actions).flexWrap !== 'wrap') throw Error('actions do not wrap');
const document = dom.window.document;
let websites = [], stagingBuilds = [];
const requests = [];
function _setWebsites(value) { websites = value; }
function _esc(value) { const el = document.createElement('span'); el.textContent = value; return el.innerHTML; }
function featureBadges() { return ''; }
function statusBadge() { return ''; }
async function apiFetch(url) {
    requests.push(url);
    return url.includes('page=1')
        ? { items: [{name:'First', local_path:'/output/staging/site_123/react'}], pages: 2, staging_builds: [{name:'<test build>', url:'/output/staging/test/index.html'}] }
        : { items: [{name:'Second'}], pages: 2 };
}
    eval(fetchFunction + '\n' + rowFunction + '\n' + listFunction + `
    loadAllSites().then(() => {
        const rows = document.querySelectorAll('#allSitesBody tr');
        if (requests.length !== 2 || rows.length !== 3 || !rows[2].textContent.includes('<test build>')) throw Error('missing listing');
        if (rows[0].cells.length !== 9 || rows[0].cells[1].textContent !== 'site_123') throw Error('incorrect registered folder');
        if (rows[0].querySelectorAll('.site-actions button').length !== 5) throw Error('missing website actions');
        if (rows[1].cells[1].textContent !== '—' || rows[2].cells[1].textContent !== '<test build>') throw Error('incorrect staging folder');
        if (rows[2].cells.length !== 9) throw Error('incorrect staging columns');
        if (rows[2].querySelectorAll('a').length !== 1 || rows[2].querySelector('button')) throw Error('unsafe build actions');
        if (rows[2].querySelector('test')) throw Error('unescaped build name');
    }).catch(error => { console.error(error); process.exitCode = 1; });
`);
'''
        subprocess.run([node, "-e", script], cwd=pathlib.Path(__file__).resolve().parents[1], check=True)


def test_dashboard_notifies_open_preview_after_theme_save():
        import shutil
        import subprocess

        import pytest

        node = shutil.which("node")
        if not node:
                pytest.skip("Node.js is required for the dashboard test")
        script = r'''
const fs = require('fs');
const { JSDOM } = require('jsdom');
const source = fs.readFileSync('frontend/dashboard.js', 'utf8');
const saveFunction = source.slice(source.indexOf('async function saveEditSite()'), source.indexOf('function openStorageSettings('));
const dom = new JSDOM('<input id="editSiteId" value="site-id"><input id="editSiteName" value="Example"><input id="editSiteDomain"><input id="editSiteTheme" value="dark">', {url:'https://example.test'});
const preview = new JSDOM('<link rel="stylesheet" href="/output/staging/site/main.css">', {url:'https://example.test/output/staging/site/index.html'});
const document = dom.window.document, window = dom.window;
const getElementById = document.getElementById.bind(document);
document.getElementById = id => id === 'stagingIframe' ? {contentDocument: preview.window.document} : getElementById(id);
const API = '/api/v1', stagedWebsiteId = 'site-id', websites = [{website_id:'site-id'}];
const notifications = [];
class BroadcastChannel { constructor(name) { this.name = name; } postMessage(data) { notifications.push([this.name, data]); } close() {} }
function headers() { return {}; }
function toast() {}
function closeModal() {}
function refreshRow() {}
async function fetch() { return {ok:true, json:async () => ({theme_applied:true})}; }
eval(saveFunction + `
    saveEditSite().then(() => {
        const href = preview.window.document.querySelector('link').href;
        if (!href.includes('wb_theme=') || notifications[0][0] !== 'wb-theme-site-id' || notifications[0][1].theme !== 'dark') throw Error('preview was not notified');
    }).catch(error => { console.error(error); process.exitCode = 1; });
`);
'''
        subprocess.run([node, "-e", script], cwd=pathlib.Path(__file__).resolve().parents[1], check=True)
