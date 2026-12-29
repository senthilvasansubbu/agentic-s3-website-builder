"""
Tests for the website CRUD endpoints:
  POST   /api/v1/websites          — create
  GET    /api/v1/websites/{id}     — read (if such a route exists) or build-status
  PATCH  /api/v1/websites/{id}     — update
  DELETE /api/v1/websites/{id}     — delete
"""
import uuid


AUTH_HEADER = lambda token: {"Authorization": f"Bearer {token}"}

CREATE_PAYLOAD = {
    "name": "pytest-bakery",
    "title": "The Pytest Bakery",
    "description": "Fresh tests daily",
    "theme": "modern",
    "classification": "food",
    "num_pages": 1,
}


def test_create_website_returns_id(client, verified_user):
    r = client.post(
        "/api/v1/websites",
        json=CREATE_PAYLOAD,
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 200
    body = r.json()
    assert "website_id" in body


def test_create_website_unauthenticated_returns_401(client):
    r = client.post("/api/v1/websites", json=CREATE_PAYLOAD)
    assert r.status_code == 401


def test_create_website_unknown_theme_returns_400(client, verified_user):
    payload = {**CREATE_PAYLOAD, "theme": "does-not-exist"}
    r = client.post(
        "/api/v1/websites",
        json=payload,
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 400


def _create_site(client, verified_user) -> str:
    r = client.post(
        "/api/v1/websites",
        json=CREATE_PAYLOAD,
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 200
    return r.json()["website_id"]


def test_update_website_title(client, verified_user):
    wid = _create_site(client, verified_user)
    r = client.patch(
        f"/api/v1/websites/{wid}",
        json={"title": "Updated Title"},
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 200


def test_update_website_nothing_to_update(client, verified_user):
    wid = _create_site(client, verified_user)
    r = client.patch(
        f"/api/v1/websites/{wid}",
        json={},
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 200
    assert "Nothing" in r.json().get("message", "")


def test_theme_update_changes_staged_css_without_regenerating_content(client, verified_user, _in_memory_db, tmp_path, monkeypatch):
    from config.settings import settings

    monkeypatch.setattr(settings, "OUTPUT_DIR", str(tmp_path))
    site_dir = tmp_path / "staging" / "theme-site"
    site_dir.mkdir(parents=True)
    html = '<html><head><link rel="stylesheet" href="main.css"></head><body><h1>Keep this content</h1></body></html>'
    (site_dir / "index.html").write_text(html, encoding="utf-8")
    (site_dir / "main.css").write_text(':root { --primary: red; } .card { background: white; }', encoding="utf-8")
    website_id = str(uuid.uuid4())
    _in_memory_db.execute(
        "INSERT INTO websites (website_id, user_id, name, theme, local_path) VALUES (?, ?, ?, ?, ?)",
        (website_id, verified_user["user_id"], "Theme Site", "dark", str(site_dir)),
    )

    response = client.patch(f"/api/v1/websites/{website_id}", json={"theme": "dark"}, headers=AUTH_HEADER(verified_user["token"]))
    assert response.status_code == 200 and response.json()["theme_applied"] is True
    dark_css = (site_dir / "main.css").read_text(encoding="utf-8")
    updated_html = (site_dir / "index.html").read_text(encoding="utf-8")
    assert "--primary: #7c3aed" in dark_css
    assert "background: #1e293b" in dark_css
    assert '<h1>Keep this content</h1>' in updated_html
    assert updated_html.count('id="wb-theme-updates"') == 1

    import shutil
    import subprocess

    if shutil.which("node"):
        script = r'''
const { JSDOM } = require('jsdom');
const html = require('fs').readFileSync(0, 'utf8');
let channel;
const dom = new JSDOM(html, {
    url: 'https://example.test/output/staging/theme-site/index.html',
    runScripts: 'dangerously',
    beforeParse(window) {
        window.BroadcastChannel = class { constructor(name) { this.name = name; channel = this; } };
    }
});
if (!channel || !channel.name.startsWith('wb-theme-')) throw Error('missing theme listener');
channel.onmessage({data: {theme: 'dark'}});
if (!dom.window.document.querySelector('link').href.includes('wb_theme=')) throw Error('stylesheet was not refreshed');
'''
        subprocess.run([shutil.which("node"), "-e", script], input=updated_html, text=True, check=True)

    response = client.patch(f"/api/v1/websites/{website_id}", json={"theme": "ecommerce"}, headers=AUTH_HEADER(verified_user["token"]))
    assert response.status_code == 200
    light_css = (site_dir / "main.css").read_text(encoding="utf-8")
    assert "--primary: #dd6b20" in light_css
    assert "background: #1e293b" not in light_css
    assert light_css.count("wb-theme-start") == 1
    assert (site_dir / "index.html").read_text(encoding="utf-8") == updated_html


def test_theme_update_rejects_unsupported_and_unauthorized_sites(client, verified_user, _in_memory_db, tmp_path, monkeypatch):
    from config.settings import settings
    from services.auth_service import create_access_token

    monkeypatch.setattr(settings, "OUTPUT_DIR", str(tmp_path))
    site_dir = tmp_path / "staging" / "unsupported"
    site_dir.mkdir(parents=True)
    (site_dir / "index.html").write_text('<html><head><link rel="stylesheet" href="main.css"></head><body>Keep</body></html>', encoding="utf-8")
    (site_dir / "main.css").write_text('body { color: red; }', encoding="utf-8")
    website_id = str(uuid.uuid4())
    _in_memory_db.execute(
        "INSERT INTO websites (website_id, user_id, name, theme, local_path) VALUES (?, ?, ?, ?, ?)",
        (website_id, verified_user["user_id"], "Unsupported", "modern", str(site_dir)),
    )
    other_token = create_access_token(str(uuid.uuid4()), "other@example.com", role="app_user")
    assert client.patch(f"/api/v1/websites/{website_id}", json={"theme": "dark"}, headers=AUTH_HEADER(other_token)).status_code == 404
    assert client.patch(f"/api/v1/websites/{website_id}", json={"theme": "dark"}, headers=AUTH_HEADER(verified_user["token"])).status_code == 409
    assert client.patch(f"/api/v1/websites/{website_id}", json={"theme": "unknown"}, headers=AUTH_HEADER(verified_user["token"])).status_code == 400
    assert _in_memory_db.fetchone("SELECT theme FROM websites WHERE website_id = ?", (website_id,))["theme"] == "modern"
    assert (site_dir / "main.css").read_text(encoding="utf-8") == 'body { color: red; }'


def test_delete_website(client, verified_user):
    wid = _create_site(client, verified_user)
    r = client.delete(
        f"/api/v1/websites/{wid}",
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 200


def test_delete_website_other_user_returns_404(client, verified_user, _in_memory_db):
    """A user cannot delete another user's website."""
    from services.auth_service import hash_password, create_access_token
    uid2 = str(uuid.uuid4())
    email2 = f"other_{uid2[:8]}@example.com"
    _in_memory_db.execute(
        "INSERT INTO users (user_id, email, password_hash, role, is_verified, is_active) VALUES (?, ?, ?, 'app_user', 1, 1)",
        (uid2, email2, hash_password("Pass!999")),
    )
    token2 = create_access_token(uid2, email2, role="app_user")

    # Create a website as verified_user
    wid = _create_site(client, verified_user)

    # Try to delete as uid2
    r = client.delete(
        f"/api/v1/websites/{wid}",
        headers={"Authorization": f"Bearer {token2}"},
    )
    assert r.status_code == 404


def test_build_status_unknown_website_returns_404(client, verified_user):
    fake_id = str(uuid.uuid4())
    r = client.get(
        f"/api/v1/websites/{fake_id}/build-status",
        headers=AUTH_HEADER(verified_user["token"]),
    )
    assert r.status_code == 404


def test_allowlisted_email_can_access_other_users_websites(client, _in_memory_db):
    from services.auth_service import hash_password, create_access_token

    owner_id = str(uuid.uuid4())
    owner_email = f"owner_{owner_id[:8]}@example.com"
    _in_memory_db.execute(
        "INSERT INTO users (user_id, email, password_hash, role, is_verified, is_active) VALUES (?, ?, ?, 'app_user', 1, 1)",
        (owner_id, owner_email, hash_password("Pass!999")),
    )

    allowed_id = str(uuid.uuid4())
    allowed_email = "sayeesaran.s@gmail.com"
    _in_memory_db.execute(
        "INSERT INTO users (user_id, email, password_hash, role, is_verified, is_active) VALUES (?, ?, ?, 'app_user', 1, 1)",
        (allowed_id, allowed_email, hash_password("Pass!999")),
    )
    token = create_access_token(allowed_id, allowed_email, role="app_user")

    website_id = str(uuid.uuid4())
    _in_memory_db.execute(
        "INSERT INTO websites (website_id, user_id, name, title, build_status) VALUES (?, ?, ?, ?, 'built')",
        (website_id, owner_id, "Owner Site", "Owner Title"),
    )

    r = client.get(
        f"/api/v1/websites/{website_id}/build-status",
        headers=AUTH_HEADER(token),
    )
    assert r.status_code == 200

    listing = client.get("/api/v1/websites/my", headers=AUTH_HEADER(token))
    assert listing.status_code == 200
    assert any(item["website_id"] == website_id for item in listing.json().get("items", []))


def test_staging_build_inventory_is_global_only(client, verified_user, _in_memory_db, tmp_path, monkeypatch):
    from config.settings import settings
    from services.auth_service import create_access_token

    monkeypatch.setattr(settings, "OUTPUT_DIR", str(tmp_path))
    staging = tmp_path / "staging"
    for folder in ("current", "older build", "another-owner"):
        (staging / folder).mkdir(parents=True)
        (staging / folder / "index.html").write_text("<html></html>", encoding="utf-8")
    (staging / "not-a-website").mkdir()
    (staging / "linked").symlink_to(staging / "older build", target_is_directory=True)
    _in_memory_db.execute(
        "INSERT INTO websites (website_id, user_id, name, local_path) VALUES (?, ?, ?, ?)",
        (str(uuid.uuid4()), verified_user["user_id"], "Current", str(staging / "current")),
    )

    normal = client.get("/api/v1/websites/my", headers=AUTH_HEADER(verified_user["token"]))
    assert normal.status_code == 200
    assert "staging_builds" not in normal.json()

    for role, email in (("app_user", "sayeesaran.s@gmail.com"), ("superuser", "admin@example.com")):
        token = create_access_token(str(uuid.uuid4()), email, role=role)
        response = client.get("/api/v1/websites/my", headers=AUTH_HEADER(token))
        assert response.status_code == 200
        builds = response.json()["staging_builds"]
        assert {build["name"] for build in builds} == {"older build", "another-owner"}
        assert next(build["url"] for build in builds if build["name"] == "older build") == "/output/staging/older%20build/index.html"
