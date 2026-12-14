import pytest

from agents.requirements_analyst import CLASSIFICATION_SERVICES
from app import app
from fastapi.testclient import TestClient
from tools.theme_builder import THEMES


@pytest.fixture()
def client(_in_memory_db):
    from unittest.mock import patch
    with (
        patch("services.otp_service.deliver_otp", return_value=None),
        patch("services.payment_service.create_stripe_customer", return_value="cus_test123"),
        patch("database.migrations.run_migrations", return_value=None),
        patch("agents.crew.settings.OPENAI_API_KEY", ""),
        patch("api.routes.website_builder.search_for_website_content", return_value={"results": []}),
        patch("api.routes.website_builder.social_context_for_topic", return_value={}),
    ):
        with TestClient(app, raise_server_exceptions=True) as tc:
            yield tc


@pytest.mark.parametrize("theme", sorted(THEMES))
@pytest.mark.parametrize("classification", sorted(CLASSIFICATION_SERVICES))
def test_build_endpoint_uses_fallback_and_returns_queued_response(client, theme, classification):
    if classification in {"b2b", "b2c"}:
        classification_label = classification.upper()
    else:
        classification_label = classification.replace("_", " ").title()
    import uuid
    from services.auth_service import create_access_token
    from database.snowflake_client import db

    user_id = str(uuid.uuid4())
    email = f"api_test_{user_id[:8]}@example.com"
    token = create_access_token(user_id, email, role="app_user")

    db.execute(
        "INSERT INTO users (user_id, email, password_hash, role, is_verified, is_active) VALUES (?, ?, ?, 'app_user', 1, 1)",
        (user_id, email, "hash"),
    )

    create_resp = client.post(
        "/api/v1/websites",
        json={
            "name": f"API Fallback Test {classification_label}",
            "title": f"API Fallback Test {classification_label}",
            "theme": theme,
            "classification": classification,
            "classification_label": classification_label,
            "classification_group": "B2B",
            "build_mode": "agentic_only",
            "output_target": "legacy",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert create_resp.status_code == 200, create_resp.text
    website_id = create_resp.json()["website_id"]

    build_resp = client.post(
        f"/api/v1/websites/{website_id}/build",
        json={
            "requirements": f"WEBSITE NAME: API Fallback Test {classification_label}\nBusiness Description: Modern creative studio for founders.\nClassification Label: {classification_label}",
            "build_mode": "agentic_only",
            "output_target": "legacy",
            "include_shopping_cart": False,
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert build_resp.status_code == 200, build_resp.text
    payload = build_resp.json()
    assert payload["status"] == "queued"
    assert payload["website_id"] == website_id

    import time
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    staging_dir = repo_root / "output" / "staging"

    index_file = None
    status_payload = None
    for _ in range(80):
        status_resp = client.get(
            f"/api/v1/websites/{website_id}/build-status",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status_resp.status_code == 200, status_resp.text
        status_payload = status_resp.json()
        if status_payload.get("build_status") in {"built", "fallback", "error"}:
            break
        time.sleep(0.25)

    for _ in range(20):
        candidate_files = [
            path
            for path in staging_dir.glob("**/index.html")
            if "api-fallback-test" in path.as_posix().lower()
        ]
        for candidate in candidate_files:
            try:
                html = candidate.read_text(encoding="utf-8")
            except Exception:
                continue
            if f"API Fallback Test {classification_label}" in html and "<!doctype html" in html.lower():
                index_file = candidate
                break
        if index_file is not None:
            break
        time.sleep(0.25)

    assert index_file is not None, (
        f"Expected generated HTML artifact in {staging_dir}; last build status={status_payload}"
    )
    html = index_file.read_text(encoding="utf-8")
    assert "API Fallback Test" in html
    assert classification_label in html
    assert "<!doctype html" in html.lower()
