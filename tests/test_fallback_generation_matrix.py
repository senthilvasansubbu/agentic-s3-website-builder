import pytest

from agents import crew as crew_module
from agents.requirements_analyst import CLASSIFICATION_SERVICES
from agents.wb_websitebuilder import build_website, generate_static_fallback
from tools.theme_builder import THEMES


@pytest.mark.parametrize(
    ("theme_key", "classification_label", "classification_services"),
    [
        ("modern", "Startup SaaS", "Demo, Pricing, Support"),
        ("classic", "Restaurant", "Reservations, Catering, Delivery"),
        ("ecommerce", "Salon & Spa", "Book Appointment, Membership, Gift Card"),
    ],
)
def test_generate_static_fallback_renders_html_for_theme_and_classification(
    theme_key, classification_label, classification_services
):
    prompt = f"""
WEBSITE NAME: Northstar Studio
Business Description: Modern creative studio for founders.
NAVIGATION (use exactly these items): Home | Services | About | Contact
Brand Logo URL: https://example.com/logo.png
Classification Label: {classification_label}
Classification Services: {classification_services}
    - Brand Strategy
    - Product Launch
    - Customer Stories
"""

    html = generate_static_fallback(prompt, theme_key=theme_key)

    assert isinstance(html, str)
    assert len(html) > 500
    assert "Northstar Studio" in html
    assert classification_label in html
    assert THEMES[theme_key]["primary"] in html


@pytest.mark.parametrize("theme_key", sorted(THEMES))
@pytest.mark.parametrize("classification_key", sorted(CLASSIFICATION_SERVICES))
def test_generate_static_fallback_renders_html_for_full_theme_classification_matrix(theme_key, classification_key):
    classification_label = classification_key.upper() if classification_key in {"b2b", "b2c"} else classification_key.replace("_", " ").title()
    classification_services = ", ".join(CLASSIFICATION_SERVICES[classification_key][:4])

    prompt = f"""
WEBSITE NAME: Northstar Studio
Business Description: Modern creative studio for founders.
NAVIGATION (use exactly these items): Home | Services | About | Contact
Brand Logo URL: https://example.com/logo.png
Classification Label: {classification_label}
Classification Services: {classification_services}
    - Brand Strategy
    - Product Launch
    - Customer Stories
"""

    html = generate_static_fallback(prompt, theme_key=theme_key)

    assert isinstance(html, str)
    assert len(html) > 500
    assert "Northstar Studio" in html
    assert classification_label in html
    assert THEMES[theme_key]["primary"] in html


def test_build_website_falls_back_to_static_html_when_openai_disabled(monkeypatch):
    monkeypatch.setattr(crew_module.settings, "OPENAI_API_KEY", "")

    result = build_website(
        user_requirements="WEBSITE NAME: Northstar Studio\nBusiness Description: Modern creative studio for founders.",
        project_name="Northstar",
        theme_key="modern",
        classification="startup_saas",
        classification_label="Startup SaaS",
        classification_group="B2B",
        build_mode="agentic_only",
        output_target="legacy",
    )

    assert result["status"] in {"success", "fallback"}
    assert result["fallback"] is True
    assert isinstance(result["result"], str)
    assert len(result["result"]) > 500
    assert "Northstar Studio" in result["result"]
    assert "Startup SaaS" in result["result"]
