"""Design worlds: the art direction a restaurant site is drawn in.

A world is a family of concept *directions*. A direction is a complete
point of view - tokens (palette, type pairing, shape, rhythm, motif) and
the section kit it prefers (which navigation, which hero composition,
which menu presentation). Two directions of one world differ in layout,
type and rhythm, not only in colour.

The first world is Modern Mamak / Nasi Kandar. Its three directions:

``papan_tanda``  Expressive, local. The signboard over a mamak counter:
                 condensed capitals, bottle green and turmeric, a checker
                 tile motif, the menu as a price board.
``meja_marmar``  Editorial, premium. A marble-top table and a printed
                 menu: a soft serif, hairline rules, long margins, the
                 menu as a numbered list.
``kaunter``      Conversion-first. The order counter: a sticky order bar,
                 the dishes in the first screen, the menu as cards with an
                 order button on every item.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Direction:
    key: str
    world: str
    #: Shown to the restaurant owner when they choose between concepts.
    name: str
    angle: Dict[str, str]          # the one-line stance, per language
    rationale: Dict[str, str]      # why it suits a restaurant, per language
    theme: Dict                    # a ``schema.Theme`` as plain data
    #: (section type, variant) in page order. Sections whose facts the
    #: restaurant did not give are left out when a document is built.
    kit: Tuple[Tuple[str, str], ...]
    #: Section id → tone override (which surface the section sits on).
    tones: Dict[str, str]


PAPAN_TANDA = Direction(
    key="papan_tanda",
    world="mamak",
    name="Papan Tanda",
    angle={"ms": "Berani dan tempatan", "en": "Bold and local"},
    rationale={
        "ms": "Macam papan tanda di atas kaunter mamak: huruf besar, hijau botol dan kuning kunyit, menu disusun seperti papan harga.",
        "en": "Like the signboard over a mamak counter: tall capitals, bottle green and turmeric, the menu set as a price board.",
    },
    theme={
        "world": "mamak", "direction": "papan_tanda",
        "palette": {"bg": "#FFF3D2", "surface": "#FFFAEA", "ink": "#11231B", "muted": "#4B584F", "primary": "#D4261B",
                    "accent": "#F6B81A", "band": "#0F3D2E", "on_band": "#FFF3D2"},
        "typography": {"display": "Anton", "body": "Plus Jakarta Sans", "scale": "dramatic", "display_case": "upper"},
        "shape": {"radius": "none", "border": "ink", "shadow": "hard"},
        "rhythm": "regular", "motif": "checker", "image": "frame",
    },
    kit=(
        ("header", "marquee"), ("hero", "signboard"), ("promo", "ticket"), ("menu", "board"), ("featured", "tiles"),
        ("story", "columns"), ("gallery", "grid"), ("reviews", "wall"), ("hours", "plaque"), ("delivery", "band"),
        ("faq", "accordion"), ("location", "map_split"), ("cta", "band"), ("footer", "columns"), ("whatsapp_fab", "bar"),
    ),
    tones={"hero": "band", "menu": "band", "featured": "page", "story": "surface", "reviews": "accent", "hours": "band",
           "faq": "surface", "cta": "accent"},
)

MEJA_MARMAR = Direction(
    key="meja_marmar",
    world="mamak",
    name="Meja Marmar",
    angle={"ms": "Kemas dan premium", "en": "Refined and premium"},
    rationale={
        "ms": "Macam menu bercetak di meja marmar: huruf serif yang lembut, garisan halus dan ruang lapang supaya setiap hidangan nampak istimewa.",
        "en": "Like a printed menu on a marble table: a soft serif, fine rules and open space, so every dish looks considered.",
    },
    theme={
        "world": "mamak", "direction": "meja_marmar",
        "palette": {"bg": "#F6F1E7", "surface": "#FFFDF8", "ink": "#1C1A17", "muted": "#5F584E", "primary": "#9A3B12",
                    "accent": "#C9A66B", "band": "#1C1A17", "on_band": "#F6F1E7"},
        "typography": {"display": "Fraunces", "body": "Instrument Sans", "scale": "regular", "display_case": "normal"},
        "shape": {"radius": "none", "border": "hairline", "shadow": "none"},
        "rhythm": "airy", "motif": "rule", "image": "arch",
    },
    kit=(
        ("header", "masthead"), ("hero", "editorial"), ("story", "pullquote"), ("featured", "ledger"), ("menu", "editorial"),
        ("promo", "band"), ("gallery", "strip"), ("reviews", "quotes"), ("hours", "inline"), ("delivery", "band"),
        ("faq", "columns"), ("location", "address_card"), ("cta", "split"), ("footer", "minimal"), ("whatsapp_fab", "bubble"),
    ),
    tones={"hero": "page", "story": "surface", "menu": "page", "featured": "page", "reviews": "surface", "promo": "band",
           "faq": "page", "cta": "band"},
)

KAUNTER = Direction(
    key="kaunter",
    world="mamak",
    name="Kaunter",
    angle={"ms": "Terus ke pesanan", "en": "Straight to the order"},
    rationale={
        "ms": "Macam berdiri di depan kaunter: hidangan dan harga terus nampak, butang pesan ada pada setiap item dan sentiasa dekat dengan ibu jari.",
        "en": "Like standing at the counter: dishes and prices up front, an order button on every item and always within reach of the thumb.",
    },
    theme={
        "world": "mamak", "direction": "kaunter",
        "palette": {"bg": "#FFFFFF", "surface": "#F5F1EA", "ink": "#15171C", "muted": "#585D68", "primary": "#D81E2C",
                    "accent": "#FFC531", "band": "#15171C", "on_band": "#FFFFFF"},
        "typography": {"display": "Bricolage Grotesque", "body": "Figtree", "scale": "compact", "display_case": "normal"},
        "shape": {"radius": "round", "border": "hairline", "shadow": "soft"},
        "rhythm": "compact", "motif": "none", "image": "plain",
    },
    kit=(
        ("header", "orderbar"), ("hero", "counter"), ("promo", "band"), ("featured", "rail"), ("menu", "cards"),
        ("delivery", "steps"), ("reviews", "quotes"), ("gallery", "grid"), ("story", "columns"), ("faq", "accordion"),
        ("hours", "plaque"), ("location", "map_split"), ("cta", "band"), ("footer", "columns"), ("whatsapp_fab", "bar"),
    ),
    tones={"hero": "surface", "promo": "accent", "menu": "page", "delivery": "surface", "reviews": "page", "story": "surface",
           "hours": "page", "cta": "band"},
)

WORLDS: Dict[str, Dict[str, Direction]] = {
    "mamak": {d.key: d for d in (PAPAN_TANDA, MEJA_MARMAR, KAUNTER)},
}
WORLD_NAMES: Dict[str, str] = {"mamak": "Modern Mamak / Nasi Kandar"}
DEFAULT_WORLD = "mamak"


def directions(world: str = DEFAULT_WORLD) -> List[Direction]:
    return list(WORLDS[world].values())


def direction(world: str, key: str) -> Direction:
    return WORLDS[world][key]


def find_direction(key: str) -> Direction:
    for world in WORLDS.values():
        if key in world:
            return world[key]
    raise KeyError(key)
