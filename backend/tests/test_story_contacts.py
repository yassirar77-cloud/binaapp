"""Contact details written into the story reach the page.

Weezee (Dec 2026): "Contact via WhatsApp 011-23456789 or email
hello@photos.com" was in the story, the WhatsApp field was empty and the
form has no email field. The contact section said "Email me to book your
session" over nothing at all.
"""

from __future__ import annotations

import pytest

from app.services.sections import build_spec, fallback_copy
from app.services.sections.render import render_contact, render_footer
from app.services.story_contacts import email_from_story, whatsapp_from_story

WEEZEE = ("Professional photographer specializing in weddings and events. Based in Selangor. Contact via "
          "WhatsApp 011-23456789 or email hello@photos.com. View my portfolio and book your session today.")


@pytest.mark.parametrize("story, digits", [
    (WEEZEE, "601123456789"),
    ("Kedai runcit di Klang. WhatsApp kami di talian 012-697 3105 untuk tempahan.", "60126973105"),
    ("Tempah sekarang: 019 876 5512 (WhatsApp sahaja)", "60198765512"),
    ("Wasap +6013-555 0142 atau datang ke kedai.", "60135550142"),
    # The office line is not the WhatsApp number, whichever comes first.
    ("Pejabat 03-3323 1234. WhatsApp: 017-234 9981", "60172349981"),
    ("Call 013-222 8841 or WhatsApp 012-111 7730", "60121117730"),
    ("WhatsApp 012-111 7730 or call 013-222 8841", "60121117730"),
    # One mobile number, not called anything: it is the number to reach.
    ("Bengkel motosikal di Shah Alam. Hubungi 016-420 7715.", "60164207715"),
])
def test_the_whatsapp_number_is_read_out_of_the_story(story, digits):
    assert whatsapp_from_story(story) == digits


@pytest.mark.parametrize("story", [
    "",
    "Kedai kek di Bangi, buka setiap hari.",
    # Two numbers and no word on which is WhatsApp: none is chosen.
    "Hubungi Ali 012-111 7730 atau Abu 013-222 8841.",
    # A landline is never a WhatsApp number, and a fax line is not a phone.
    "Telefon pejabat 03-3323 1234.",
    "Faks: 012-697 3105",
    # A placeholder is refused here like anywhere else.
    "WhatsApp 012-3456789",
    "Harga RM 0123456789 dan kod 20261224155143",
])
def test_no_number_is_made_up_from_the_story(story):
    assert whatsapp_from_story(story) == ""


def test_the_email_is_read_out_of_the_story():
    assert email_from_story(WEEZEE) == "hello@photos.com"
    assert email_from_story("Email kami: tempahan@kedaikakyah.my.") == "tempahan@kedaikakyah.my"
    assert email_from_story("Ikuti kami @kedaikakyah di Instagram") == ""
    assert email_from_story("", None) == ""


def _page(**over):
    fields = {
        "business_name": "Weezee", "description": WEEZEE, "language": "en", "menu_items": [], "uploaded_images": [],
        "include_whatsapp": True, "include_maps": False, "include_contact_form": False, "business_type": "services",
    }
    fields.update(over)
    return type("R", (), fields)()


def test_the_contact_section_shows_what_the_story_gave():
    request = _page(whatsapp_number=whatsapp_from_story(WEEZEE), contact_email=email_from_story(WEEZEE))
    spec = build_spec(request, language="en")
    copy = fallback_copy(spec)
    contact = render_contact(spec, copy)
    assert "https://wa.me/601123456789" in contact and 'href="tel:+601123456789"' in contact
    assert 'href="mailto:hello@photos.com"' in contact and ">hello@photos.com</a>" in contact
    # An English page says "Email", not "E-mel"; no hidden chat button stands in for the number.
    assert "Email</a>" in contact and "E-mel" not in contact and "bs-chat-open" not in contact
    footer = render_footer(spec, copy)
    assert "mailto:hello@photos.com" in footer and "wa.me/601123456789" in footer
    ms = render_contact(build_spec(_page(language="ms", contact_email="hello@photos.com"), language="ms"), copy)
    assert "E-mel</a>" in ms


class _Stop(Exception):
    pass


async def _request_the_worker_builds(monkeypatch, **task):
    """The ``WebsiteGenerationRequest`` ``run_generation_task`` hands to the
    generator, without generating anything."""
    from app import main as main_module
    seen = {}

    async def capture(request, **_kw):
        seen["request"] = request
        raise _Stop()

    monkeypatch.setattr(main_module, "supabase", None)
    monkeypatch.setattr(main_module.ai_service, "generate_website", capture)
    kw = dict(job_id="story-contacts", description=WEEZEE, business_name="Weezee", language="en", image_choice="none")
    kw.update(task)
    try:
        await main_module.run_generation_task(**kw)
    except _Stop:
        pass
    return seen["request"]


@pytest.mark.asyncio
async def test_the_worker_fills_empty_contact_fields_from_the_story(monkeypatch):
    request = await _request_the_worker_builds(monkeypatch, features={"whatsapp": True})
    assert request.whatsapp_number == "601123456789" and request.include_whatsapp is True
    assert request.contact_email == "hello@photos.com"


@pytest.mark.asyncio
async def test_the_number_the_merchant_typed_wins_over_the_story(monkeypatch):
    request = await _request_the_worker_builds(monkeypatch, features={"whatsapp": True}, whatsapp_number="017-234 9981")
    assert request.whatsapp_number == "60172349981"


@pytest.mark.asyncio
async def test_whatsapp_switched_off_stays_off(monkeypatch):
    """The merchant turned the WhatsApp feature off: the story's number
    does not bring the button back."""
    request = await _request_the_worker_builds(monkeypatch, features={"whatsapp": False})
    assert request.include_whatsapp is False and not request.whatsapp_number
    # The email is not a feature anyone switched off.
    assert request.contact_email == "hello@photos.com"
