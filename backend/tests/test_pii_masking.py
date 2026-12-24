"""Customer names, emails and phone numbers stay out of the logs.

Live test, 24 Dec 2026: ``toyyibpay_service.create_bill`` wrote the payer's
email, phone and name to the log on every payment. The fix changes only
what is logged; the request sent to ToyyibPay must stay exactly the same.
All people and contact details below are made up.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from loguru import logger

from app.core.pii import mask_email, mask_name, mask_phone

FAKE_NAME = "Zulkifli Contoh-Ujian"
FAKE_EMAIL = "zulkifli.contoh@example.test"
FAKE_PHONE = "012-555 0147"


# ---------------------------------------------------------------------------
# The helper
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("Siti Aminah", "S***"),
    ("  ali  ", "a***"),
    ("", "(none)"),
    (None, "(none)"),
])
def test_mask_name_keeps_the_first_letter_only(value, expected):
    assert mask_name(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("siti@example.test", "s***@example.test"),
    ("Siti.Aminah+kedai@Example.Test", "S***@Example.Test"),
    ("Siti Aminah <siti@example.test>", "s***@example.test"),
    ("not-an-email", "n***"),
    ("@example.test", "@***"),
    ("siti@", "s***"),
    ("", "(none)"),
    (None, "(none)"),
])
def test_mask_email_keeps_first_letter_and_domain(value, expected):
    assert mask_email(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("60125550147", "***0147"),
    ("+60 12-555 0147", "***0147"),
    ("0125550147", "***0147"),
    ("12345", "***"),
    ("no digits", "(none)"),
    (None, "(none)"),
    (60125550147, "***0147"),
])
def test_mask_phone_keeps_the_last_four_digits_only(value, expected):
    assert mask_phone(value) == expected


def test_a_masked_value_never_contains_the_original():
    assert FAKE_NAME not in mask_name(FAKE_NAME)
    assert "zulkifli.contoh" not in mask_email(FAKE_EMAIL)
    assert "5550147" not in mask_phone(FAKE_PHONE)


# ---------------------------------------------------------------------------
# ToyyibPay create_bill: same request, quieter log
# ---------------------------------------------------------------------------

def _service():
    from app.services.toyyibpay_service import ToyyibPayService

    svc = ToyyibPayService()
    svc.secret_key = "test-secret"
    svc.category_code = "testcat1"
    svc.base_url = "https://dev.toyyibpay.com"
    svc.callback_url = "https://api.example.test/api/v1/payments/toyyibpay/callback"
    svc.return_url = "https://www.example.test/payment/success"
    return svc


def _create_bill(svc, **over):
    response = MagicMock()
    response.status_code = 200
    response.text = '[{"BillCode":"abc12345"}]'
    response.json.return_value = [{"BillCode": "abc12345"}]
    lines = []
    sink = logger.add(lambda m: lines.append(m.record["message"]), level="DEBUG")
    args = dict(
        bill_name="BinaApp STARTER Subscription",
        bill_description="Langganan BinaApp Starter - 1 bulan",
        bill_amount=5.00,
        bill_email=FAKE_EMAIL,
        bill_phone=FAKE_PHONE,
        bill_name_customer=FAKE_NAME,
        bill_external_reference_no="SUB_starter_0000aaaa1111bbbb2222",
    )
    args.update(over)
    try:
        with patch("app.services.toyyibpay_service.requests.post", return_value=response) as post:
            result = svc.create_bill(**args)
    finally:
        logger.remove(sink)
    return result, post, lines


def test_create_bill_sends_exactly_the_same_request_as_before():
    result, post, _ = _create_bill(_service())

    assert post.call_count == 1
    (url,), kwargs = post.call_args
    assert url == "https://dev.toyyibpay.com/index.php/api/createBill"
    assert set(kwargs) == {"data", "timeout"} and kwargs["timeout"] == 30
    # Every field, in the order the gateway has always been sent, with the
    # payer's real details: nothing masked, renamed, added or dropped.
    assert list(kwargs["data"].items()) == [
        ("userSecretKey", "test-secret"),
        ("categoryCode", "testcat1"),
        ("billName", "BinaApp STARTER Subscription"),
        ("billDescription", "Langganan BinaApp Starter - 1 bulan"),
        ("billPriceSetting", 1),
        ("billPayorInfo", 1),
        ("billAmount", 500),
        ("billReturnUrl", "https://www.example.test/payment/success"),
        ("billCallbackUrl", "https://api.example.test/api/v1/payments/toyyibpay/callback"),
        ("billExternalReferenceNo", "SUB_starter_0000aaaa1111bbbb2222"),
        ("billTo", "Zulkifli ContohUjian"),
        ("billEmail", "zulkifli.contoh@example.test"),
        ("billPhone", "60125550147"),
        ("billSplitPayment", 0),
        ("billSplitPaymentArgs", ""),
        ("billPaymentChannel", "0"),
        ("billContentEmail", "Terima kasih atas pembayaran untuk BinaApp STARTER Subscription"),
        ("billChargeToCustomer", 1),
        ("billExpiryDate", ""),
        ("billExpiryDays", 3),
    ]
    assert result == {
        "success": True,
        "bill_code": "abc12345",
        "payment_url": "https://dev.toyyibpay.com/abc12345",
    }


def test_create_bill_log_carries_no_name_email_or_phone():
    _, _, lines = _create_bill(_service())
    log = "\n".join(lines)

    assert "Creating ToyyibPay bill" in log  # the lines are still written
    for secret in (FAKE_EMAIL, "zulkifli.contoh", "Zulkifli", "ContohUjian", "60125550147", "125550147", "5550147"):
        assert secret not in log, secret
    assert "Email: z***@example.test" in log
    assert "Phone: ***0147" in log
    assert "Customer: Z***" in log
    assert "test-secret" not in log


def test_a_phone_that_cannot_be_formatted_is_not_logged_whole():
    svc = _service()
    lines = []
    sink = logger.add(lambda m: lines.append(m.record["message"]), level="DEBUG")
    try:
        assert svc._format_phone("0125550147999999") == "60123456789"  # falls back, as before
    finally:
        logger.remove(sink)
    log = "\n".join(lines)
    assert "Invalid phone length" in log and "125550147999999" not in log


# ---------------------------------------------------------------------------
# Other log lines
# ---------------------------------------------------------------------------

#: Files whose log lines were printing a customer's email or phone. Each must
#: pass such a value through a mask_* helper.
CLEANED_FILES = [
    "app/services/toyyibpay_service.py",
    "app/services/email_service.py",
    "app/services/subscription_reminder_service.py",
    "app/services/ai_email_support.py",
    "app/services/email_polling_service.py",
    "app/cron/subscription_cron.py",
    "app/api/v1/endpoints/payments.py",
    "app/api/v1/endpoints/auth.py",
    "app/api/v1/endpoints/email_polling.py",
    "app/api/v1/endpoints/email_support.py",
    "app/api/v1/endpoints/menu_delivery.py",
    "app/api/v1/endpoints/wishes.py",
    "app/utils/whatsapp.py",
    "app/main.py",
]

_LOG_CALL = re.compile(r"\b(?:logger\.(?:trace|debug|info|success|warning|error|critical|exception)|print)\(")
_RAW_CONTACT = re.compile(
    r"\{\s*(?:[\w.]*?(?:email|phone)\w*|current_user(?:\.get\(|\[)['\"]email['\"][^}]*|"
    r"email_data\[['\"](?:from|sender_email|sender_name)['\"]\]|msg\.from_)\s*(?:![rsa])?(?::[^}]*)?\}",
    re.IGNORECASE,
)
#: Interpolations that mention "email" but carry no address.
_HARMLESS = re.compile(
    r"\{\s*(?:email_sent|self\.email|len\(\w+\)|email_result\[[^\]]+\]|email_data\['uid'\]|email_error|MAX_EMAIL_ATTEMPTS)\s*\}"
)


@pytest.mark.parametrize("relative", CLEANED_FILES)
def test_log_lines_do_not_print_a_raw_email_or_phone(relative):
    source = (Path(__file__).resolve().parents[1] / relative).read_text(encoding="utf-8")
    offenders = []
    for number, line in enumerate(source.splitlines(), 1):
        if not _LOG_CALL.search(line):
            continue
        cleaned = _HARMLESS.sub("", line)
        if _RAW_CONTACT.search(cleaned):
            offenders.append(f"{relative}:{number}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
