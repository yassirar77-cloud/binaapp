"""
How a saved page says "this site uses BinaApp delivery".

The delivery ordering code leaves one of these markers in the page when the
merchant switched delivery on. The serving middleware and the publish step
read them to decide whether to add the "Pesan Delivery" button.

The marker ``binaapp-delivery-btn`` is the id of that button. The composed
page's order-bar script names the same id in a CSS selector
(``#binaapp-delivery-btn``) so it can stay out of the button's way, and a
plain substring test read that selector as the marker: every page with an
order bar got a "Pesan Delivery" button, delivery switched on or not
(Kedai ikan wee, 25 Dec 2026: delivery was off in the form, the site had
no delivery zones, and the button was there; four older live sites too).
A selector is a reference to the button, never the button.
"""

_SELECTOR = "#binaapp-delivery-btn"

DELIVERY_MARKERS = (
    "binaapp-delivery-btn",       # the inline delivery button (its id)
    "showDeliveryPage",           # delivery page JS function
    "deliveryMenuData",           # inline ordering system JS variable
    "deliveryCart",               # inline ordering system JS variable
    "Delivery Button - BinaApp",  # HTML comment from injection
)


def _without_selectors(html: str) -> str:
    return (html or "").replace(_SELECTOR, "")


def has_delivery_markers(html: str) -> bool:
    """True when the page carries delivery content from the build step."""
    text = _without_selectors(html)
    return any(marker in text for marker in DELIVERY_MARKERS)


def has_delivery_button(html: str) -> bool:
    """True when the page already has the delivery button itself."""
    return "binaapp-delivery-btn" in _without_selectors(html)
