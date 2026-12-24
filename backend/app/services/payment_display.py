"""Which payment methods a page may show.

The create page sends ``payment.cod = true`` for every business: it is
the form's default, not a choice. A wedding photographer who never opened
the payment settings got "Cash on delivery (COD)" in the footer and in
the FAQ (Weezee, Dec 2026). Nothing a service business sells is
delivered, so for one of them COD is shown only when the merchant chose
it:

* the form says so (``payment.cod_explicit``: the merchant touched the
  COD switch), or
* the story says so ("COD", "bayar semasa terima", "cash on delivery"),
  or
* the delivery system is switched on for the site.

Shops that hand over goods (food, bakery, clothing, retail, flowers,
phones, pet supplies) keep the form's value as it is. Pure functions.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional

#: Image subjects (image_subjects.SUBJECTS) that hand goods to a customer.
_GOODS_SUBJECTS = frozenset({"clothing", "retail", "florist", "phone_shop", "pets"})
_GOODS_VERTICALS = frozenset({"food", "bakery", "clothing"})
_COD_IN_STORY_RE = re.compile(
    r"\bcod\b|cash\s+on\s+delivery|bayar(?:an)?\s+(?:semasa|bila|masa|ketika|waktu)\s+(?:terima|sampai|hantar)|"
    r"tunai\s+(?:semasa|bila|masa)\s+(?:terima|sampai)",
    re.IGNORECASE,
)


def is_service_business(business_type: Optional[str], business_name: Optional[str], description: Optional[str]) -> bool:
    """Whether the business sells work rather than goods that change
    hands: a salon, a photographer, an air-cond service, a homestay."""
    from app.services import image_subjects
    from app.services.business_types import detect_business_type, normalize_business_type

    vertical = normalize_business_type(business_type) or detect_business_type(str(description or ""))
    if vertical in _GOODS_VERTICALS:
        return False
    subject = image_subjects.subject_for(vertical, business_name, description)
    if subject is None:  # F&B by its words
        return False
    return subject.key not in _GOODS_SUBJECTS


def cod_was_chosen(payment: Any, description: Optional[str], *, delivery_on: bool = False) -> bool:
    if delivery_on:
        return True
    if isinstance(payment, dict) and payment.get("cod_explicit") is True:
        return True
    return bool(_COD_IN_STORY_RE.search(str(description or "")))


def shown_payment_methods(
    payment: Any,
    *,
    business_type: Optional[str] = None,
    business_name: Optional[str] = None,
    description: Optional[str] = None,
    delivery_on: bool = False,
) -> List[str]:
    """The methods the page shows, from the form's ``payment`` dict."""
    if not isinstance(payment, dict):
        return []
    methods = [key for key in ("cod", "qr") if payment.get(key)]
    if (
        "cod" in methods
        and is_service_business(business_type, business_name, description)
        and not cod_was_chosen(payment, description, delivery_on=delivery_on)
    ):
        methods.remove("cod")
    return methods
