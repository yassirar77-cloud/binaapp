"""UX round 2: one main contact action per section, rows that are one tap
target, and floats that make room for the phone order bar.

Browser behaviour (taps, the bar, the chat bubble) is exercised by
``scripts/interaction_qa.py``; these tests pin the markup and CSS it relies on.
"""

from __future__ import annotations

import re

from tests.test_composer_v2 import _page

from app.services.templates import (
    FLOAT_GUARD_ID,
    FLOAT_GUARD_SNIPPET,
    FLOAT_GUARD_VERSION_MARK,
    ensure_float_guard,
)


def _contact(html: str) -> str:
    start = html.index('id="contact"')
    end = html.find("</section>", start)
    return html[start:end]


# ---------------------------------------------------------------------------
# Contact hierarchy
# ---------------------------------------------------------------------------

def test_salon_contact_leads_with_the_booking_form_and_whatsapp_is_secondary():
    spec, _, html = _page("salon")
    assert spec.include_contact_form
    contact = _contact(html)
    # the form itself is filled into this slot later in the pipeline
    form_at = contact.index('id="binaapp-contact-slot"')
    assert contact.index('<div class="bs-form-main">') < form_at
    assert '<div class="bs-form-main">' in contact
    assert '<details class="bs-form-more">' not in contact
    # WhatsApp stays (nothing is removed), as a ghost button after the form
    wa = re.search(r'<a [^>]*class="bs-btn bs-btn-ghost bs-btn-wa-ghost"[^>]*href="https://wa\.me/60\d+', contact)
    assert wa and wa.start() > form_at
    assert 'class="bs-btn bs-btn-wa"' not in contact


def test_shop_contact_leads_with_whatsapp_and_keeps_the_form_one_tap_away():
    spec, _, html = _page("kek")
    assert spec.include_contact_form
    contact = _contact(html)
    wa = contact.index('class="bs-btn bs-btn-wa"')
    more = contact.index('<details class="bs-form-more">')
    assert wa < more
    assert contact.count('id="binaapp-contact-slot"') == 1
    assert contact.index('id="binaapp-contact-slot"') > more
    assert "<summary>" in contact[more:]


# ---------------------------------------------------------------------------
# Menu rows
# ---------------------------------------------------------------------------

def test_a_menu_row_has_one_link_stretched_over_it_and_no_text_tap_target():
    _, _, html = _page("mamak")
    rows = re.findall(r'<li class="bmf-card[^"]*">(.*?)</li>', html, re.S)
    assert rows
    for row in rows:
        assert len(re.findall(r"<(a|button|input|select|textarea|summary)\b", row)) == 1
    css = html[: html.index("<body")]
    assert ".bmf-list .bmf-order::before{content:\"\";position:absolute;inset:0}" in css
    assert ".bmf-card:has(.bmf-order) .bmf-body > :not(.bmf-foot)" in css and "{pointer-events:none}" in css
    # nothing may transform or filter the link, in any state: either would make
    # it the containing block of its ::before and shrink the overlay to the button
    for rule in re.findall(r"[^{}]*\.bmf-list \.bmf-order[^{]*\{[^}]*\}", css):
        assert not re.search(r"(transform|filter):(?!none)", rule.split("{", 1)[1]), rule
    # the base menu CSS brightens a link on :hover (a tap sets :hover): overridden
    assert ".bmf-list .bmf-order:hover,#menu .binaapp-menu-block .bmf-list .bmf-order:active," in css
    assert "{transform:none;filter:none}" in css
    # at least 44px (2.75rem at 16px) both ways
    assert "min-width:2.75rem;min-height:2.75rem" in css


# ---------------------------------------------------------------------------
# Floats and the order bar
# ---------------------------------------------------------------------------

def test_chat_bubble_steps_aside_while_the_order_bar_is_up_unless_the_chat_is_open():
    _, _, html = _page("mamak")
    assert 'id="bs-orderbar"' in html
    assert "html.bs-bar-on:not(.binaapp-chat-open) #binaapp-chat-btn{visibility:hidden!important" in html
    assert "html.bs-bar-on #whatsapp-button{visibility:hidden!important" in html
    assert "env(safe-area-inset-bottom" in html


def test_float_guard_ignores_the_order_bar_and_rechecks_after_page_state_changes():
    assert "#bs-orderbar" in FLOAT_GUARD_SNIPPET
    assert "MutationObserver" in FLOAT_GUARD_SNIPPET
    assert FLOAT_GUARD_VERSION_MARK in FLOAT_GUARD_SNIPPET


def test_ensure_float_guard_adds_it_once_and_upgrades_an_older_copy():
    page = "<html><body><p>hi</p></body></html>"
    once = ensure_float_guard(page)
    assert once.count(FLOAT_GUARD_ID + '"') == 1 and ensure_float_guard(once) == once

    old = ('<html><body><p>hi</p><style id="binaapp-float-guard-css">#x{}</style>'
           '<script id="binaapp-float-guard">(function(){window.__old=1})();</script></body></html>')
    up = ensure_float_guard(old)
    assert "__old" not in up and "#x{}" not in up
    assert up.count('id="binaapp-float-guard-css"') == 1
    assert up.count('<script id="binaapp-float-guard"') == 1
    assert FLOAT_GUARD_VERSION_MARK in up
    assert up.index("<p>hi</p>") < up.index(FLOAT_GUARD_VERSION_MARK) < up.index("</body>")
