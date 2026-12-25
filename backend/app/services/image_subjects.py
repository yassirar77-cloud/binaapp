"""
Category-locked image subjects (Round 2, §A1).

A laundry site came back with a chef plating food and two people shaking
hands, because the non-food prompt templates described a *kind* of picture
("skilled professional at work with a client") instead of the *subject*.
Every generated image now starts with a subject clause from this table —
chosen by the vertical and the merchant's own words — and non-F&B prompts
are scrubbed of F&B wording before they leave. The negative prompt is the
same everywhere: no text, no letters, no logo, no watermark, no people's
faces (labels are HTML; faces are a privacy and credibility risk).

Pure module; ``ai_service`` applies it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple, List, Sequence

#: The universal negative prompt (§A1). Providers with a negative_prompt
#: field receive NEGATIVE_TERMS; providers without one get NEGATIVE_PROMPT
#: appended as positive-phrased exclusions.
NEGATIVE_PROMPT = (
    "no text, no letters, no words, no lettering, no numbers, no captions, no signage, no labels, "
    "no printed amounts, no signboards, no writing of any kind, no watermark, no logo anywhere in the image, "
    "no people's faces"
)
NEGATIVE_TERMS = "text, letters, words, logo, watermark, signage, label, people's faces, faces, portrait"

_FNB_WORDS = (
    "dish", "dishes", "plated", "plating", "chef", "chefs", "restaurant", "cuisine", "appetizing", "appetising",
    "food photography", "food", "meal", "meals", "delicious", "tasty", "menu", "cooking", "kitchen", "kuih",
    "nasi", "gravy", "buffet", "cafe", "café", "coffee", "beverage", "drink",
)
_FNB_WORD_RE = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in sorted(_FNB_WORDS, key=len, reverse=True)) + r")\b", re.IGNORECASE)


@dataclass(frozen=True)
class ImageSubject:
    key: str
    vision_label: str  # what the vision check asks the image to match
    hero_clause: str  # prepended to every hero prompt
    item_clause: str  # template with {item}
    verticals: Tuple[str, ...]
    keywords: Tuple[str, ...] = ()
    #: An extra sentence for the vision check, where the category has a
    #: detail the general rubric gets wrong.
    vision_note: str = ""
    #: Scenes for the stricter second attempt, where "the same picture with
    #: nobody in it" is not a picture of the category. One per slot, so a
    #: gallery is not four copies of one scene. They name no item (the
    #: model letters item names across the picture). Empty:
    #: ``stricter_prompt`` empties the first prompt.
    retry_clauses: Tuple[str, ...] = ()
    #: First-attempt scenes for item slots, one per slot, for a category
    #: whose "items" are not objects (a photographer's packages). They name
    #: no item: "Wedding Photography" in a prompt is a couple's faces, every
    #: time, and the check then refuses the picture. Empty: the item clause.
    scene_clauses: Tuple[str, ...] = ()
    #: Service words → the objects that tell that service apart from the
    #: others on the page. A salon's haircut, keratin and colour cards all
    #: came back as the same chair in the same room: the item clause drew
    #: the room. First match wins; no match: the item clause.
    service_scenes: Tuple[Tuple[Tuple[str, ...], str], ...] = ()
    #: Second attempt for a category whose item IS an object (a garment, a
    #: product): the same item in another presentation. A retry that only
    #: adds "no text" to the first prompt draws the first picture again.
    item_retry_clause: str = ""
    #: The category's own goods are food (raw fish, meat, produce), so the
    #: check's "food in a non-F&B image" rule does not apply to it.
    food_allowed: bool = False


SUBJECTS: Tuple[ImageSubject, ...] = (
    ImageSubject(
        key="laundry",
        vision_label="a self-service laundromat / laundry shop (washing machines, dryers, folded clothes)",
        hero_clause="self-service laundromat interior, rows of front-load washing machines and dryers, clean bright, product photography",
        item_clause="{item} in a self-service laundromat, front-load washing machine or dryer, folded clean laundry, clean bright, product photography",
        verticals=("services", "general"),
        keywords=("dobi", "laundry", "laundromat", "layan diri", "cuci baju", "mesin basuh", "pengering", "dry clean", "dry-clean", "dobi layan"),
    ),
    ImageSubject(
        key="salon",
        vision_label="a hair or beauty salon (salon chair, mirror, styling tools)",
        hero_clause="salon chair, large mirror, styling tools on the counter, clean modern salon interior, soft daylight",
        item_clause="{item}, close-up of the tools and products for it laid out on a salon counter, soft daylight, no people",
        service_scenes=(
            (("keratin", "rebonding", "smoothing", "straighten", "relaxing", "lurus"),
             "a flat iron, a wide-tooth comb and a bowl of smooth white hair cream with an applicator brush on a "
             "marble salon counter, a long glossy straight hair swatch laid beside them, close-up, soft daylight, no people"),
            (("colour", "color", "warna", "balayage", "highlight", "ombre", "bleach", "dye", "tint", "babylight"),
             "a hair colour mixing bowl with a tint brush, folded foil sheets and a fan of dyed hair swatches in "
             "several shades on a salon counter, close-up, soft daylight, no people"),
            (("perm", "curl", "kerinting", "wave", "ikal"),
             "perm rods and hair rollers in a tray with a curled hair swatch beside them on a salon counter, "
             "close-up, soft daylight, no people"),
            (("wash", "blow", "cuci", "shampoo", "syampu", "dry", "set rambut"),
             "a salon backwash basin with a folded white towel and a hair dryer with a round brush beside it, "
             "soft daylight, no people"),
            (("cut", "potong", "gunting", "trim", "fringe", "layer", "bob"),
             "hairdressing scissors, a cutting comb and sectioning clips laid on a folded black cutting cape, "
             "close-up, soft daylight, no people"),
            (("scalp", "kulit kepala", "hair spa", "treatment", "rawatan rambut", "mask", "protein", "botox"),
             "a hair treatment mask in a plain bowl with a brush, a steamer hood and a folded warm towel in a "
             "salon, close-up, soft daylight, no people"),
            (("facial", "muka", "skin", "kulit wajah"),
             "a facial treatment bed with rolled white towels, a jade roller and small plain unlabelled jars on a "
             "tray, soft daylight, no people"),
            (("manicure", "pedicure", "nail", "kuku", "gel"),
             "a manicure table with nail files, a row of plain unlabelled nail polish bottles and a small hand "
             "towel, close-up, soft daylight, no people"),
            (("makeup", "make-up", "solek", "mekap", "andaman", "bridal"),
             "makeup brushes fanned out beside an open eyeshadow palette and a plain compact on a vanity table, "
             "close-up, soft warm light, no people"),
            (("lash", "bulu mata", "brow", "kening"),
             "eyelash extension tweezers and a tray of lash strips on a white towel, close-up, soft daylight, no people"),
            (("massage", "urut", "spa", "aromaterapi", "refleksologi"),
             "a spa treatment bed with rolled towels, a plain bottle of massage oil and smooth stones, warm light, no people"),
            (("wax", "threading", "bulu"),
             "a wax warmer with wooden spatulas and folded cloth strips on a clean treatment trolley, soft daylight, no people"),
        ),
        verticals=("salon",),
        keywords=("salon", "rambut", "hair", "spa", "kecantikan", "beauty", "facial", "makeup", "bridal", "kuku", "nail", "manicure"),
    ),
    ImageSubject(
        key="barber",
        vision_label="a barbershop (barber chair, clippers, mirror)",
        hero_clause="barbershop interior, leather barber chair, clippers and combs on the counter, mirror, clean and bright",
        item_clause="{item}, close-up of the barber tools for it laid out on the counter, clean barbershop, no people",
        service_scenes=(
            (("shave", "cukur", "razor", "beard", "janggut", "jambang", "misai"),
             "a straight razor, a shaving brush and a bowl of shaving foam on a folded towel on a barbershop "
             "counter, close-up, warm light, no people"),
            (("colour", "color", "warna", "dye", "bleach", "highlight"),
             "a hair colour mixing bowl with a tint brush and folded foil sheets on a barbershop counter, close-up, no people"),
            (("wash", "cuci", "shampoo", "syampu", "scalp", "treatment", "rawatan"),
             "a barbershop wash basin with a folded towel and plain unlabelled bottles, soft light, no people"),
            (("kid", "kanak", "budak", "child"),
             "a small booster seat on a leather barber chair with a comb and child-size cape, bright barbershop, no people"),
            (("cut", "potong", "gunting", "fade", "trim", "crop", "style", "pomade"),
             "electric hair clippers with guard combs, barber scissors and a comb laid on a black cape, close-up, "
             "barbershop counter, no people"),
        ),
        verticals=("salon", "services"),
        keywords=("barber", "barbershop", "gunting rambut lelaki", "grooming", "fade"),
    ),
    ImageSubject(
        # Before workshop and retail: a phone shop's AI images all came back
        # with Apple / Samsung logos and battery labels and every one was
        # rejected as text (Mobile Hub Seremban, two live runs: no photo on
        # the page). Unbranded devices with blank backs, nothing printed.
        key="phone_shop",
        vision_label="a phone shop or phone repair counter (smartphones, phone parts, small repair tools)",
        hero_clause=(
            "generic unbranded smartphones with plain blank backs and dark screens on a clean grey repair mat, "
            "precision screwdrivers, tweezers and a suction cup beside them, bright daylight, product photography, "
            "no brand logos, no printed markings, no labels on any device or part"
        ),
        item_clause=(
            "{item} on a generic unbranded smartphone with a plain blank back and a dark screen, precision repair "
            "tools on a clean grey repair mat, product photography, no brand logos, no printed markings, no labels"
        ),
        verticals=("general", "services"),
        keywords=("telefon", "handphone", "smartphone", "phone", "iphone", "android", "skrin", "screen replacement",
                  "battery replacement", "tukar bateri", "tempered glass", "phone case", "casing", "gadget", "tablet"),
    ),
    ImageSubject(
        # Its own subject, before workshop: an air-conditioning business's
        # three services ("Normal Service", "Chemical Wash", "Gas Top-up")
        # were all drawn as "tools on a workbench" (job ea1eddee's trade).
        key="aircond",
        vision_label=(
            "an air-conditioning service (a split air-conditioner indoor or outdoor unit, its filters or "
            "coils, or the tools used to service it)"
        ),
        hero_clause=(
            "a clean plain white split air-conditioner on the wall of a bright living room, a step ladder and "
            "an open tool bag below it, no markings, wide view, no people"
        ),
        item_clause=(
            "{item}, a plain white split air-conditioner with its front cover open and service tools on a step "
            "ladder beside it, no markings, bright room, no people"
        ),
        service_scenes=(
            (("chemical", "kimia", "overhaul", "wash", "cuci"),
             "a wall-mounted split air-conditioner with its front cover open, a blue wash bag fitted under it and "
             "a water spray cleaning the cooling fins, plain white unit with no markings, bright room, no people"),
            (("gas", "top-up", "top up", "refill", "isi"),
             "a refrigerant cylinder and a hose set connected to the service valves of a plain outdoor "
             "air-conditioner compressor unit, no markings, no readable dials, daylight, no people"),
            (("install", "pasang", "pemasangan", "relocat", "pindah"),
             "a new plain white split air-conditioner unit mounted on a clean wall, a step ladder and a cordless "
             "drill below it, no markings, bright room, no people"),
            (("normal", "biasa", "basic", "general", "servis", "service", "selenggara", "maintenance"),
             "the washable filters of a split air-conditioner being rinsed clean under a tap, the plain white "
             "indoor unit open on the wall behind, no markings, bright room, no people"),
            (("repair", "baiki", "rosak", "bocor", "leak", "troubleshoot"),
             "the open casing of a plain outdoor air-conditioner compressor unit with a screwdriver set and a "
             "multimeter with a blank screen on the ground beside it, no markings, daylight, no people"),
        ),
        verticals=("services", "general"),
        keywords=("aircond", "air cond", "air-cond", "aircon", "penghawa dingin", "penyaman udara", "air conditioner",
                  "air-conditioner", "air conditioning"),
    ),
    ImageSubject(
        key="workshop",
        vision_label="a repair or service workshop (tools, equipment, workbench, vehicle, plumbing or electrical parts)",
        hero_clause="service workshop bench with tools and equipment laid out, clean and organised, bright daylight, product photography",
        item_clause="{item}, the tools and parts for it laid out on a clean workbench, product photography",
        service_scenes=(
            (("tayar", "tyre", "tire", "rim", "alignment", "balancing"),
             "a car wheel with a plain tyre on a workshop floor beside a wheel wrench and a jack, no markings, no people"),
            (("minyak", "oil", "enjin", "engine", "tune"),
             "an open car bonnet with a clean engine bay, an oil funnel and a plain unlabelled oil can on the "
             "fender cover, workshop, no markings, no people"),
            (("brek", "brake"),
             "a car brake disc and caliper with the wheel removed, tools on a tray beside it, workshop, no markings, no people"),
            (("bateri", "battery"),
             "a plain unlabelled car battery on a workbench with jump leads and a spanner beside it, no markings, no people"),
            (("paip", "plumb", "pipe", "sinki", "tandas", "leak", "bocor"),
             "a pipe wrench, plumber's tape and new pipe fittings laid beside an open sink cabinet, clean and bright, no people"),
            (("wiring", "elektrik", "electric", "lampu", "suis", "db box"),
             "an electrician's pliers, a tester screwdriver and coils of wire laid on a clean workbench, no markings, no people"),
        ),
        verticals=("services", "general"),
        keywords=("bengkel", "workshop", "paip", "plumbing", "elektrik", "electrical", "repair", "baiki", "servis kereta", "bengkel kereta", "bengkel motor", "aircond kereta", "car aircond", "minyak hitam", "engine oil", "tayar", "brek", "mekanik", "renovation", "kontraktor", "pembinaan", "wiring", "cctv"),
    ),
    ImageSubject(
        key="cleaning",
        vision_label="a cleaning service (cleaning equipment, spotless interior)",
        hero_clause="spotless home interior with professional cleaning equipment neatly arranged, bright daylight",
        item_clause="{item}, cleaning equipment and supplies arranged neatly in a spotless interior, bright daylight",
        verticals=("services", "general"),
        keywords=("pembersihan", "cleaning", "cuci rumah", "housekeeping", "sanitasi", "pest control", "kawalan serangga"),
    ),
    ImageSubject(
        key="tuition",
        vision_label="a tuition or learning centre (desks, books, whiteboard)",
        hero_clause="bright tuition classroom with desks, books and a clean whiteboard, no people, daylight",
        item_clause="{item}, textbooks and stationery on a tidy desk in a bright classroom, no people",
        verticals=("services", "general"),
        keywords=("tuisyen", "tuition", "kelas", "pusat tuisyen", "mengaji", "tadika", "kindergarten", "akademi", "bimbingan"),
    ),
    ImageSubject(
        # A wedding photographer's page went out with no photograph on it
        # (Weezee, live). The clauses below draw the photographer's WORK, a
        # couple from behind at a venue, and the check then asked for "a
        # photography or creative studio (camera, lights, backdrop)" and
        # counted the silhouettes as faces: all five images were rejected,
        # twice each. The label is the picture the clauses ask for, and a
        # person whose face cannot be made out is not a face.
        key="photography",
        vision_label=(
            "a photographer's or videographer's work or equipment: a camera and lens, a printed photo album, "
            "wedding or event details such as rings, a bouquet or a table setting, a decorated venue, or "
            "studio lights and a backdrop (people, if any, only in silhouette, from behind or at a distance)"
        ),
        # The first prompts used to ask for a couple "from behind". The image
        # model drew their faces anyway, the check refused the picture, and
        # every slot was generated twice (job ea5fff8d: five pictures, 320
        # seconds, none on the page). The first attempt now draws what a
        # photographer's page can show without anybody in it.
        hero_clause=(
            "an elegant decorated wedding venue at golden hour, a flower arch, warm string lights and a laid "
            "table, wide view, artistic professional photography, no people"
        ),
        item_clause=(
            "{item}, a plain unbranded professional camera with a lens resting beside a closed linen photo "
            "album on a wooden table, soft window light, no logos, no markings, no people"
        ),
        scene_clauses=(
            "a plain unbranded professional camera and two lenses laid on a wooden table, soft window light, "
            "shallow depth of field, no logos, no markings, no people",
            "a closed linen-covered wedding photo album tied with a ribbon beside a small bouquet on a wooden "
            "table, soft window light, nothing printed on the cover, no people",
            "close-up of two wedding rings resting on a flower bouquet, shallow depth of field, warm light, "
            "artistic professional photography, no people",
            "a decorated wedding dais with flowers and draped fabric in an event hall, warm evening light, "
            "artistic professional photography, no people",
        ),
        vision_note=(
            "People are what a photographer photographs. A person seen from behind, far away, or as a dark "
            "silhouette whose eyes, nose and mouth cannot be made out does NOT count as a face. A face whose "
            "features can be made out, even in profile or in dim light, DOES count as a face."
        ),
        # The second attempt is another subject, not the first one reworded.
        retry_clauses=(
            "a decorated event hall with rows of empty chairs, flower arrangements and hanging lights, warm "
            "evening light, artistic professional photography, no people",
            "a photography studio with softbox lights on stands and a plain paper backdrop, an empty stool in "
            "the middle, no logos, no people",
            "close-up detail photograph of a flower arrangement and table decorations at an event, shallow "
            "depth of field, warm light, artistic professional photography, no people",
            "a plain unbranded professional camera on a tripod in a softly lit event hall, warm lights blurred "
            "behind it, no logos, no markings, no people",
        ),
        verticals=("services", "general"),
        keywords=("fotografi", "photography", "photographer", "jurugambar", "videografi", "videography", "studio", "photo booth"),
    ),
    ImageSubject(
        key="fitness",
        vision_label="a gym or fitness studio (equipment, mats, weights)",
        hero_clause="bright fitness studio with dumbbells, mats and equipment neatly arranged, no people",
        item_clause="{item}, fitness equipment for it arranged in a bright studio, no people",
        verticals=("services", "general"),
        keywords=("gym", "fitness", "senaman", "yoga", "pilates", "muay thai", "personal trainer"),
    ),
    ImageSubject(
        key="clinic",
        vision_label="a clinic or wellness centre (treatment room, equipment)",
        hero_clause="clean bright clinic treatment room with equipment neatly arranged, no people",
        item_clause="{item}, clinic equipment and supplies in a clean bright treatment room, no people",
        verticals=("services", "general"),
        keywords=("klinik", "clinic", "dental", "gigi", "fisioterapi", "physio", "urut", "massage", "rawatan"),
    ),
    ImageSubject(
        # Combs and scissors on a table are a barber's as much as a pet
        # groomer's, and the check refused them twice as "human hair
        # styling tools" (live sweep of every category). The animal is what
        # makes the picture a pet shop's.
        key="pets",
        vision_label="a pet grooming salon or pet shop (a pet, a grooming table, pet supplies)",
        hero_clause=(
            "pet grooming salon, a small fluffy dog sitting on a grooming table, pet brushes and folded towels "
            "beside it, clean and bright, no people"
        ),
        item_clause=(
            "{item}, a freshly groomed small fluffy dog or cat sitting on a pet grooming table, a pet brush and "
            "a folded towel beside it, bright interior, no people"
        ),
        verticals=("services", "general"),
        keywords=("pet", "haiwan", "kucing", "anjing", "grooming haiwan", "petshop", "pet shop"),
    ),
    ImageSubject(
        # A car drawn from the front carries a maker's badge and a number
        # plate, and detailing products carry labels: both attempts at both
        # pictures were refused for lettering (live sweep).
        key="carwash",
        vision_label="a car wash or auto detailing bay (car, foam, water, detailing tools)",
        hero_clause=(
            "car wash bay, the side of a freshly washed plain unbranded car covered in foam, water spray, a "
            "bucket and microfibre cloths, no badge, no number plate, bright daylight"
        ),
        item_clause=(
            "{item}, close-up of the glossy side panel and wheel of a clean plain unbranded car in a wash bay, "
            "a plain bucket, a sponge and microfibre cloths beside it, plain unlabelled bottles, no badge, "
            "no number plate"
        ),
        verticals=("services", "general"),
        keywords=("car wash", "cuci kereta", "detailing", "polish kereta", "coating"),
    ),
    ImageSubject(
        key="printing",
        vision_label="a printing or signage shop (printer, paper, banner rolls)",
        hero_clause="print shop with a large-format printer, paper rolls and finished prints stacked neatly, bright interior",
        item_clause="{item}, printed samples and materials on a clean table in a print shop",
        verticals=("services", "general"),
        keywords=("printing", "cetak", "percetakan", "banner", "bunting", "sticker", "signage"),
    ),
    ImageSubject(
        key="florist",
        vision_label="a florist (flowers, bouquets, vases)",
        hero_clause="florist shop with fresh flower bouquets in vases and buckets, soft daylight",
        item_clause="{item}, fresh flower arrangement on a clean table, soft daylight",
        verticals=("general", "services"),
        keywords=("florist", "bunga", "flower", "bouquet", "jambangan"),
    ),
    ImageSubject(
        key="clothing",
        # A boutique sells bags, shoes and scarves too: a tote bag was
        # refused as "an accessory, not a garment" (live).
        vision_label=(
            "clothing or fashion (a garment, or a fashion accessory such as a bag, shoes or a scarf, as a "
            "flat-lay, on a hanger or on a mannequin)"
        ),
        # The hero is cropped to a wide banner. A flat-lay of folded cloth
        # cropped that way was a strip of black fabric (boutique, live): the
        # hero is the whole rail, seen from far enough to survive the crop.
        hero_clause=(
            "a clothing rail of colourful garments on wooden hangers in a bright boutique, every garment "
            "visible from shoulder to hem, wide view with space around the rail, soft daylight, plain "
            "unbranded garments"
        ),
        item_clause=(
            "flat-lay or mannequin shot of {item}, the whole piece in frame, plain background, clean studio "
            "lighting, product photography, one plain unbranded piece"
        ),
        item_retry_clause=(
            "{item} hanging on a plain wooden hanger against a plain light wall, front view, the whole piece in "
            "frame from shoulder to hem, nothing printed on it, no label, no tag, no people"
        ),
        # Three clothing drafts lost 11 of 15 photographs to the text check,
        # most of them for the maker's label the model sews into a collar.
        vision_note=(
            "A small sewn-in neck label, care tag or leather patch whose writing cannot be read is part of a "
            "garment and does NOT count as text. A caption, a printed or overlaid word, a product name or a "
            "brand name that can be read DOES count as text."
        ),
        verticals=("clothing",),
        keywords=("baju", "kurung", "kebaya", "hijab", "tudung", "fesyen", "fashion", "pakaian", "apparel", "clothing", "garment", "streetwear", "butik", "boutique", "t-shirt", "jersey"),
    ),
    # Sellers of RAW fish, meat and produce. They were classified as
    # restaurants (their words are ingredient words) and every photo came
    # back as a cooked dish: fried fish in sambal for "Ikan Kembung", a
    # curry for "Sotong" (Kedai ikan wee, 25 Dec 2026). The goods as they
    # lie on the counter are the subject, and the check is told that a
    # cooked dish is the wrong picture.
    ImageSubject(
        key="fishmonger",
        vision_label="fresh raw fish and seafood for sale (whole uncooked fish, prawns, squid or shellfish, usually on ice)",
        hero_clause=(
            "fresh whole raw fish, grey-green raw prawns and squid laid out on crushed ice at a clean fish market "
            "counter, uncooked, glistening, bright natural daylight, seen from above, no people"
        ),
        item_clause=(
            "{item}, fresh whole raw fish laid on crushed ice at a clean fish market counter, uncooked, "
            "seen from above, natural daylight, no people"
        ),
        item_retry_clause=(
            "two fresh whole raw fish side by side on a bed of crushed ice, uncooked, nothing else in the picture, "
            "seen from above, soft daylight, nothing written or printed anywhere, no people"
        ),
        service_scenes=(
            (("udang", "prawn", "shrimp"),
             # Colour is stated: "raw prawns" alone came back orange, which is
             # how a prawn looks once it is boiled (kedaijer, 25 Dec 2026).
             "a pile of fresh raw whole prawns in their shells on crushed ice, uncooked, the shells grey-green and "
             "translucent with dark bands, not orange and not pink, seen from above, natural daylight, no people"),
            (("sotong", "squid", "cumi"),
             "fresh raw whole squid on crushed ice, uncooked, seen from above, natural daylight, no people"),
            (("ketam", "crab"),
             "fresh raw whole crabs on crushed ice, uncooked, seen from above, natural daylight, no people"),
            (("kerang", "lala", "kupang", "siput", "clam", "mussel", "cockle"),
             "fresh raw shellfish in their shells on crushed ice, uncooked, seen from above, natural daylight, no people"),
        ),
        vision_note=(
            "The fish or seafood must be RAW and uncooked, as it is sold at a market. A cooked, fried, grilled "
            "or plated meal, a curry, a sauce or rice does NOT match the category."
        ),
        verticals=("general",),
        keywords=("kedai ikan", "pasar ikan", "gerai ikan", "ikan segar", "pembekal ikan", "borong ikan",
                  "fishmonger", "fish market", "fresh fish", "hasil laut", "seafood", "nelayan", "jeti",
                  "udang", "sotong", "ketam", "siakap", "kembung", "tenggiri", "bawal", "kerapu"),
        food_allowed=True,
    ),
    ImageSubject(
        key="butcher",
        vision_label="fresh raw meat or poultry for sale (uncooked cuts on a butcher's counter or tray)",
        hero_clause=(
            "fresh raw cuts of beef and whole raw chicken arranged on a clean steel butcher's counter, uncooked, "
            "bright clean lighting, seen from above, no people"
        ),
        item_clause=(
            "{item}, fresh raw uncooked cuts arranged on a clean steel tray at a butcher's counter, "
            "seen from above, bright clean lighting, no people"
        ),
        item_retry_clause=(
            "fresh raw uncooked cuts of beef on a plain steel tray, nothing else in the picture, seen from above, "
            "soft light, nothing written or printed anywhere, no people"
        ),
        service_scenes=(
            (("ayam", "chicken"),
             "fresh raw whole chicken and raw chicken pieces on a clean steel tray, uncooked, seen from above, bright clean lighting, no people"),
            (("kambing", "mutton", "lamb"),
             "fresh raw cuts of mutton on a clean steel tray, uncooked, seen from above, bright clean lighting, no people"),
        ),
        vision_note=(
            "The meat or poultry must be RAW and uncooked, as it is sold at a butcher's. A cooked, fried, grilled "
            "or plated meal, a curry, a sauce or rice does NOT match the category."
        ),
        verticals=("general",),
        keywords=("kedai daging", "daging segar", "daging lembu", "daging kambing", "pembekal daging", "butcher",
                  "kedai ayam", "ayam segar", "ayam proses", "pembekal ayam", "kedai potong"),
        food_allowed=True,
    ),
    ImageSubject(
        key="greengrocer",
        vision_label="fresh vegetables or fruit for sale (whole uncooked produce on a stall, in crates or baskets)",
        hero_clause=(
            "fresh whole vegetables and fruit piled in crates and baskets at a clean market stall, uncooked, "
            "bright natural daylight, no people"
        ),
        item_clause=(
            "{item}, fresh whole uncooked produce piled in a basket at a clean market stall, "
            "seen from above, natural daylight, no people"
        ),
        item_retry_clause=(
            "fresh whole vegetables and fruit in a plain woven basket, nothing else in the picture, seen from above, "
            "soft daylight, nothing written or printed anywhere, no people"
        ),
        vision_note=(
            "The produce must be whole and uncooked, as it is sold at a market. A cooked or plated meal, a salad "
            "bowl, a juice or a dessert does NOT match the category."
        ),
        verticals=("general",),
        keywords=("kedai sayur", "gerai sayur", "sayur segar", "sayur-sayuran", "pembekal sayur", "kedai buah",
                  "gerai buah", "buah segar", "buah-buahan", "pembekal buah", "pasar tani", "greengrocer",
                  "fresh vegetables", "fresh fruit"),
        food_allowed=True,
    ),
    ImageSubject(
        key="retail",
        vision_label="retail products on display (product photography)",
        hero_clause="the shop's products arranged on a plain surface, clean studio lighting, product photography",
        item_clause="product photography of {item} on a plain surface, clean studio lighting",
        item_retry_clause=(
            "{item}, one single plain unbranded piece centred on a seamless light backdrop, seen from above, "
            "nothing printed on it, no packaging, no label, no people"
        ),
        verticals=("general", "clothing"),
        keywords=("kedai", "runcit", "produk", "product", "gadget", "telefon", "hardware", "aksesori", "accessories", "borong", "online shop"),
    ),
    ImageSubject(
        # A homestay fell through to services_generic ("tools and equipment
        # of the trade"): Z.ai drew toy house models and tool benches with
        # the room names printed on them, the vision check rejected all of
        # them and the page went out with no photos (Homestay Bukit Damai
        # test, Studio resort look). The place itself is the subject: the
        # building in its setting, the rooms, the view.
        key="lodging",
        vision_label="a holiday stay: homestay, chalet, villa or resort (the building, a guest room, or the scenery around it)",
        hero_clause=(
            "a holiday chalet or villa with a wooden veranda, set among tropical greenery and misty hills, "
            "soft morning light, architectural travel photography, no people"
        ),
        item_clause=(
            "{item}, a cosy guest room of a holiday chalet, neatly made bed, warm wood furniture, large window "
            "onto tropical greenery, soft daylight, interior photography, no people"
        ),
        verticals=("services", "general"),
        keywords=("homestay", "home stay", "chalet", "villa", "resort", "penginapan", "menginap", "inap desa",
                  "glamping", "guesthouse", "guest house", "hotel", "motel", "airbnb", "kabin", "cabin", "retreat",
                  "bilik sewa", "rumah tumpangan", "staycation"),
    ),
    ImageSubject(
        # An accountant's "tools of the trade" are calculators, screens and
        # filled-in forms: every one of them carries digits or writing, and
        # the hero and the item picture were each refused twice (live sweep
        # of every category). The room the client sits in has none.
        key="office",
        vision_label="a professional office or consulting firm (a desk, chairs, a meeting table, an office interior)",
        hero_clause=(
            "bright modern office meeting room, a bare wooden table with empty chairs around it, a potted plant, "
            "a large window with soft daylight, interior photography, no people"
        ),
        item_clause=(
            "{item}, a tidy consultation desk with two empty chairs facing it, a potted plant, a closed plain "
            "notebook and a pen, bright modern office, soft daylight, no people"
        ),
        verticals=("services", "general"),
        keywords=("akaun", "accounting", "bookkeeping", "simpan kira", "cukai", "audit", "perunding", "konsult", "consult",
                  "peguam", "guaman", "lawyer", "law firm", "insurans", "insurance", "takaful", "hartanah", "real estate",
                  "property agent", "setiausaha syarikat", "company secretary", "kewangan", "financial"),
    ),
    ImageSubject(
        key="services_generic",
        vision_label="a service business workspace (tools and equipment of the trade, no people)",
        hero_clause="the tools and equipment of the service laid out in a clean, bright workspace, no people, product photography",
        item_clause="{item}, the tools and equipment for it laid out in a clean bright workspace, no people",
        verticals=("services",),
    ),
)

_BY_KEY: Dict[str, ImageSubject] = {s.key: s for s in SUBJECTS}
_VERTICAL_DEFAULT = {
    "services": "services_generic",
    "salon": "salon",
    "clothing": "clothing",
    "general": "retail",
}


#: The safe fallback: stock photos for a category, used ONLY when every
#: generated picture for the page failed (the provider was down, or the
#: check refused them all) so a site that asked for pictures never ships
#: with none. Each id below was opened and looked at: it shows the
#: category, with no face and nothing written on it. (The older stock
#: pool in ai_service is not used for this: its "baju kurung" is a plate
#: of sushi and its "tyre" is a game controller.) A category with no
#: entry has no fallback, and the build is flagged for a human instead.
FALLBACK_PHOTOS: Dict[str, Tuple[str, ...]] = {
    "laundry": ("1545173168-9f1947eebb7f", "1582735689369-4fe89db7114c"),
    "salon": ("1521590832167-7bcbfaa6381f", "1560066984-138dadb4c035"),
    "barber": ("1585747860715-2ba37e788b70",),
    "phone_shop": ("1556656793-08538906a9f8",),
    "aircond": ("1601993198415-19d86ae28424",),
    "workshop": ("1530046339160-ce3e530c7d2f", "1486262715619-67b85e0b08d3"),
    "cleaning": ("1563453392212-326f5e854473", "1527515637462-cff94eecc1ac"),
    "tuition": ("1497633762265-9d179a990aa6",),
    "photography": (
        "1452587925148-ce544e77e70d", "1516035069371-29a1b244cc32", "1464366400600-7168b8af9bc3",
        "1519167758481-83f550bb49b3", "1487530811176-3780de880c2d",
    ),
    "fitness": ("1534438327276-14e5300c3a48", "1517836357463-d25dfeac3438"),
    "clinic": ("1629909613654-28e377c37b09",),
    "pets": ("1548199973-03cce0bbc87b", "1450778869180-41d0601e046e", "1514888286974-6c03e2ca1dba"),
    "carwash": ("1520340356584-f9917d1eea6f",),
    "printing": ("1503694978374-8a2fa686963a",),
    "florist": ("1487530811176-3780de880c2d",),
    "clothing": ("1489987707025-afc232f7ea0f", "1567401893414-76b7b1e5a7a5", "1441986300917-64674bd600d8"),
    "retail": ("1607082348824-0a96f2a4b9da",),
    "fishmonger": ("1615141982883-c7ad0e69fd62", "1498654200943-1088dd4438ae"),
    "butcher": ("1551028150-64b9f398f678",),
    "greengrocer": ("1566385101042-1a0aa0c1268c", "1573246123716-6b1782bfc499", "1610832958506-aa56368176cf"),
    "lodging": ("1631049307264-da0ec9d70304", "1566073771259-6a8506099945", "1522708323590-d24dbb6b0267"),
    "office": ("1497366811353-6870744d04b2", "1497366216548-37526070297c"),
}


def fallback_photo_urls(subject: Optional[ImageSubject]) -> List[str]:
    """The category's safe stock photos, in order (hero first)."""
    if subject is None:
        return []
    return [
        f"https://images.unsplash.com/photo-{photo_id}?w=1200&q=80"
        for photo_id in FALLBACK_PHOTOS.get(subject.key, ())
    ]


def is_fnb_vertical(vertical: Optional[str]) -> bool:
    return (vertical or "").lower() in ("food", "bakery")


def _keyword_in(keyword: str, haystack: str) -> bool:
    """A keyword of three letters or fewer counts only as a whole word:
    "pet" is inside "petang" and "karpet", and a shop open "hingga 2
    petang" with no other keyword was given pet-shop photos. Longer
    keywords keep matching inside a word ("aircon" in "aircond")."""
    if len(keyword) <= 3:
        return re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", haystack) is not None
    return keyword in haystack


def subject_for(vertical: Optional[str], *texts: Optional[str]) -> Optional[ImageSubject]:
    """The image subject for a non-F&B business, from the merchant's own
    words first and the vertical's default second. None for F&B (the
    curated dish prompts own that path)."""
    v = (vertical or "general").lower()
    if is_fnb_vertical(v):
        return None
    haystack = " ".join(t for t in texts if t).lower()
    best: Optional[Tuple[int, ImageSubject]] = None
    for subject in SUBJECTS:
        if not subject.keywords:
            continue
        score = sum(2 if " " in kw else 1 for kw in subject.keywords if _keyword_in(kw, haystack))
        if score:
            # The merchant's words decide; the vertical only breaks ties.
            score += 1 if v in subject.verticals else 0
            if best is None or score > best[0]:
                best = (score, subject)
    if best:
        return best[1]
    return _BY_KEY.get(_VERTICAL_DEFAULT.get(v, "retail"))


#: Brand names in an item ("Screen Replacement (iPhone 11-13)", "Used
#: Samsung A54") make the image model draw that brand's logo, which the
#: text check then rejects. Image prompts get the generic word instead.
_BRAND_WORDS = {
    "iphone": "smartphone", "ipad": "tablet", "macbook": "laptop", "airpods": "wireless earbuds", "apple": "",
    "samsung": "smartphone", "galaxy": "", "huawei": "smartphone", "xiaomi": "smartphone", "redmi": "smartphone",
    "oppo": "smartphone", "vivo": "smartphone", "realme": "smartphone", "honor": "smartphone", "nokia": "smartphone",
    "sony": "", "asus": "", "lenovo": "", "pixel": "smartphone", "infinix": "smartphone",
    "nike": "", "adidas": "", "puma": "", "dyson": "", "philips": "", "panasonic": "", "daikin": "",
}
_BRAND_RE = re.compile(r"\b(?:" + "|".join(sorted(_BRAND_WORDS, key=len, reverse=True)) + r")\b(?:\s+[a-z]?\d+[a-z]*(?:\s*-\s*\d+)?)?", re.IGNORECASE)


def scrub_brands(text: str) -> str:
    """'Screen Replacement (iPhone 11-13)' → 'Screen Replacement (smartphone)';
    'Used Samsung A54' → 'Used smartphone'-ish. For image prompts only."""
    def _sub(m: "re.Match") -> str:
        word = m.group(0).split()[0].lower()
        return _BRAND_WORDS.get(word, "")
    out = _BRAND_RE.sub(_sub, text or "")
    out = re.sub(r"\(\s*\)", "", out)
    out = re.sub(r"\s{2,}", " ", out)
    return re.sub(r"\s+([,)])", r"\1", out).strip()


def scrub_fnb_wording(prompt: str) -> str:
    """Remove F&B words from a non-F&B prompt (the words, not the sentence)."""
    cleaned = _FNB_WORD_RE.sub("", prompt or "")
    cleaned = re.sub(r"\s*,\s*,+", ",", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"^[\s,]+|[\s,]+$", "", cleaned)
    return cleaned


def has_fnb_wording(prompt: str) -> bool:
    return bool(_FNB_WORD_RE.search(prompt or ""))


def with_negative(prompt: str) -> str:
    """Append the universal negative prompt as positive-phrased exclusions
    (idempotent) — for providers with no negative_prompt field."""
    text = (prompt or "").rstrip().rstrip(",")
    if "no people's faces" in text.lower():
        return text
    return f"{text}, {NEGATIVE_PROMPT}"


#: Malay garment words → what to draw. GLM-Image does not know "Kebaya
#: Labuh" as a thing, so it wrote the words on the picture as a caption;
#: given the garment in plain picture words it draws it. Longest first.
_GARMENT_WORDS: Tuple[Tuple[str, str], ...] = (
    # "Baju Kurung Moden" came back as an open-front cardigan: "tunic" alone
    # lets the model choose the front. A kurung is pulled on over the head.
    ("baju kurung moden", "closed-front pullover long-sleeved knee-length tunic with a round neckline and no buttons or front opening, worn with a matching long skirt"),
    ("baju kurung kedah", "loose closed-front pullover hip-length tunic with a round neckline and no front opening, worn with a matching long skirt"),
    ("baju kurung", "closed-front pullover long-sleeved knee-length tunic with a round neckline and no front opening, worn with a matching long skirt"),
    ("baju melayu", "men's long-sleeved tunic with matching trousers"),
    ("kebaya labuh", "long fitted long-sleeved blouse with a front opening and a long skirt"),
    ("baju kebaya", "fitted long-sleeved blouse with a front opening and a long skirt"),
    ("kebaya", "fitted long-sleeved blouse with a front opening and a long skirt"),
    ("kurung", "closed-front pullover long-sleeved knee-length tunic with a round neckline and no front opening, worn with a matching long skirt"),
    ("jubah", "long loose ankle-length robe dress"),
    ("telekung", "white prayer garment set"),
    ("tudung bawal", "plain square hijab headscarf of thin silky fabric"),
    ("tudung sarung", "plain slip-on hijab headscarf"), ("tudung", "plain hijab headscarf of thin silky fabric"),
    ("selendang", "long shawl"), ("kain batik", "batik-patterned cloth"), ("kain pelikat", "checked sarong"),
    ("kain sarung", "sarong"), ("kain ela", "bolt of cloth"), ("songket", "gold-thread brocade"), ("sampin", "brocade waist cloth"),
    ("songkok", "black velvet cap"), ("kemeja-t", "t-shirt"), ("baju t", "t-shirt"), ("kemeja", "button-up shirt"),
    ("seluar pendek", "shorts"), ("seluar", "trousers"), ("jaket", "jacket"), ("blaus", "blouse"), ("gaun", "dress"),
    ("baju raya", "festive outfit"), ("baju", "top"), ("kasut", "shoes"), ("tali pinggang", "belt"), ("stokin", "socks"),
    ("beg tote", "plain tote bag"), ("beg tangan", "plain handbag"), ("beg galas", "plain backpack"),
    ("beg sandang", "plain sling bag"), ("beg", "plain bag"), ("dompet", "plain wallet"), ("topi", "plain cap"),
    ("sandal", "sandals"), ("selipar", "slippers"), ("kerongsang", "brooch"), ("kanvas", "canvas"), ("kulit", "leather"),
    ("lengan panjang", "long-sleeved"), ("lengan pendek", "short-sleeved"), ("kanak-kanak", "children's"), ("budak", "children's"),
    ("lelaki", "men's"), ("wanita", "women's"), ("perempuan", "women's"), ("labuh", "long"), ("moden", "modern"),
    ("harian", "everyday"), ("sutera", "silk"), ("kapas", "cotton"), ("corak", "patterned"), ("bunga", "floral"),
    ("merah jambu", "pink"), ("hitam", "black"), ("putih", "white"), ("merah", "red"), ("biru", "blue"), ("hijau", "green"),
    ("kuning", "yellow"), ("kelabu", "grey"), ("coklat", "brown"), ("krim", "cream"), ("ungu", "purple"),
)
_GARMENT_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(k) for k, _ in sorted(_GARMENT_WORDS, key=lambda kv: -len(kv[0]))) + r")(?![\w-])",
    re.IGNORECASE,
)
_GARMENT_MAP = {k: v for k, v in _GARMENT_WORDS}


def garment_words(text: Optional[str]) -> str:
    """A clothing item's name in words the image model can draw."""
    return _GARMENT_RE.sub(lambda m: _GARMENT_MAP[m.group(0).lower()], str(text or ""))


#: Malay fish names → the fish to draw, for a fishmonger's items. The
#: image model does not know "kembung", and a name it does not know is
#: lettered across the picture. Longest first.
_FISH_WORDS: Tuple[Tuple[str, str], ...] = (
    ("ikan kembung", "Indian mackerel"), ("ikan siakap", "sea bass"), ("ikan tenggiri", "Spanish mackerel"),
    ("ikan bawal", "pomfret"), ("ikan kerapu", "grouper"), ("ikan merah", "red snapper"),
    ("ikan selar", "yellowtail scad"), ("ikan cencaru", "torpedo scad"), ("ikan pari", "stingray"),
    ("ikan keli", "catfish"), ("ikan patin", "river catfish"), ("ikan tongkol", "small tuna"),
    ("ikan jenahak", "golden snapper"), ("ikan bilis", "dried anchovies"),
    ("kembung", "Indian mackerel"), ("siakap", "sea bass"), ("tenggiri", "Spanish mackerel"),
    ("bawal", "pomfret"), ("kerapu", "grouper"), ("jenahak", "golden snapper"), ("tongkol", "small tuna"),
    ("udang harimau", "tiger prawns"), ("udang galah", "giant river prawns"), ("udang", "prawns"),
    ("sotong", "squid"), ("ketam", "crab"), ("kerang", "cockles"), ("ikan", "fish"),
)
_FISH_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(k) for k, _ in sorted(_FISH_WORDS, key=lambda kv: -len(kv[0]))) + r")(?![\w-])",
    re.IGNORECASE,
)
_FISH_MAP = {k: v for k, v in _FISH_WORDS}


def fish_words(text: Optional[str]) -> str:
    """A fishmonger's item in words the image model can draw."""
    return _FISH_RE.sub(lambda m: _FISH_MAP[m.group(0).lower()], str(text or ""))


_COPULA_RE = re.compile(r"^(?:ialah|adalah|merupakan|is|are)\b[\s,:;-]*", re.IGNORECASE)


def without_business_name(context: Optional[str], business_name: Optional[str]) -> str:
    """The business context of an image prompt with the shop's own name
    taken out. GLM-Image letters a proper name it is given across the
    picture ("BUTTIK BENANG DEMO" over a kebaya), the text check rejects
    the picture, and the page loses its photograph. What the business
    sells is what the image needs; its name is HTML, never pixels."""
    text = re.sub(r"\s+", " ", str(context or "")).strip()
    name = re.sub(r"\s+", " ", str(business_name or "")).strip()
    if not text or not name:
        return text
    text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" ,;:.-")
    return _COPULA_RE.sub("", text).strip(" ,;:.-")


def plain_hero_prompt(subject: ImageSubject) -> str:
    """Last attempt at a hero photograph: the category's own scene and
    nothing else. No item names and no business text, the two things the
    model turns into captions."""
    return with_negative(
        f"{subject.hero_clause}, simple composition, plain surfaces, nothing written or printed anywhere"
    )


def service_scene(subject: ImageSubject, item: Optional[str]) -> str:
    """The scene that tells this service apart ("Keratin" → flat iron and
    treatment cream; "Potong Rambut" → scissors and comb), or "" when the
    category has none for it."""
    low = f" {str(item or '').lower()} "
    for words, scene in subject.service_scenes:
        if any(w in low for w in words):
            return scene
    return ""


def lock_prompt(
    kind: str,
    subject: ImageSubject,
    *,
    item: Optional[str] = None,
    context: Optional[str] = None,
    extra: Optional[str] = None,
    variant: int = 0,
) -> str:
    """Build a category-locked prompt: subject clause first, then the item
    and the business context (and any extra composition clause), F&B
    wording scrubbed, negative appended.

    ``variant`` is the slot number. A category with ``scene_clauses`` draws
    one of those per slot instead of the item's name; a service the
    category has a scene for (``service_scenes``) draws that scene. Both
    describe the whole picture, so the business line is left out of them:
    it lists everything else the shop does, and the model draws that."""
    if kind == "hero":
        body = subject.hero_clause
    else:
        named = scrub_brands((item or "the service").strip()) or "the service"
        scene = service_scene(subject, named)
        if subject.scene_clauses:
            body = subject.scene_clauses[max(variant - 1, 0) % len(subject.scene_clauses)]
            context = None
        elif scene:
            body = scene
            context = None
        else:
            drawn = (
                garment_words(named) if subject.key == "clothing"
                else fish_words(named) if subject.key == "fishmonger"
                else named
            )
            body = subject.item_clause.format(item=drawn)
            if drawn != named:
                # A garment the glossary knows is fully described already. The
                # business line lists everything else the shop sells, and the
                # model drew that instead: "Tudung Bawal" came back as a tunic.
                context = None
    if context:
        context = scrub_brands(scrub_fnb_wording(context))
        body = f"{body}, for the business: {garment_words(context) if subject.key == 'clothing' else context}"
    if extra:
        body = f"{body}, {extra.strip().rstrip(',')}"
    return with_negative(scrub_fnb_wording(body))


_MENU_LABEL_SPLIT_RE = re.compile(r"\s+[–—-]\s+")
_SET_PREFIX_RE = re.compile(r"^\s*(?:set|combo|paket|pakej|menu)\s+(?:[a-z0-9]\b\s*)?", re.IGNORECASE)
_LABEL_WORDS_RE = re.compile(r"\b(?:signature|special|istimewa|best\s*seller|favourite|favorite|hot|new|baru|promo)\b", re.IGNORECASE)
_PORTION_RE = re.compile(r"\(\s*\d+\s*(?:pcs?|pieces?|keping|biji|ketul)\s*\)", re.IGNORECASE)


#: Words that carry a menu row's label and nothing a camera could show.
_NOTHING_WORDS = frozenset({
    "set", "combo", "paket", "pakej", "package", "menu", "item", "pilihan", "option",
    "biasa", "normal", "basic", "asas", "standard", "regular", "ekonomi", "economy", "premium",
    "special", "spesial", "istimewa", "signature", "promo", "baru", "new", "hot",
    "besar", "kecil", "sederhana", "large", "small", "medium", "jumbo", "mini",
    "lain", "lain-lain", "lainlain", "other", "others", "dan", "and", "servis", "service",
    "pax", "orang", "pcs", "pc", "keping", "biji", "ketul",
})


def names_nothing(name: Optional[str]) -> bool:
    """True when an item's name says nothing that can be photographed:
    "Set A", "Biasa", "Special", "Lain-lain", "Item 1", "Pakej 1".

    An image model asked for a picture of "set a" invents one. A fish
    shop's "Set A" (twice) and "Biasa" came back as beef rendang with
    rice. The row keeps its name and price and is shown without a photo."""
    words = re.findall(r"[a-z]+(?:-[a-z]+)*", str(name or "").lower())
    return not [w for w in words if len(w) > 1 and w not in _NOTHING_WORDS]


def food_dish_subject(name: str) -> str:
    """What a food photo should show for a menu row: the dish, with the
    menu label (set code, signature/special badge words, portion counts)
    taken off. "Set Panglima Signature – Ayam Gepuk Telur Mata" →
    "Ayam Gepuk Telur Mata"; "Set Sotong Krispy" → "Sotong Krispy";
    "Pedal Ayam Goreng (3 pcs)" → "Pedal Ayam Goreng". An image model
    given the full label writes it into the picture."""
    text = re.sub(r"\s+", " ", str(name or "")).strip()
    if not text:
        return text
    parts = _MENU_LABEL_SPLIT_RE.split(text, maxsplit=1)
    if len(parts) == 2 and parts[1].strip():
        head, tail = parts
        if _SET_PREFIX_RE.match(head) or _LABEL_WORDS_RE.search(head):
            text = tail
    text = _PORTION_RE.sub("", text)
    stripped = _SET_PREFIX_RE.sub("", text)
    text = stripped if stripped.strip() else text
    text = _LABEL_WORDS_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip(" -–—,") or str(name).strip()


#: Malay dish words → plain English for the last, dish-only attempt (the
#: image model letters a Malay menu name into the photo far more often
#: than it does a plain description). Longest phrases first.
_FOOD_EN: Sequence[Tuple[str, str]] = (
    ("kari kepala ikan", "fish head curry"), ("kari ayam", "chicken curry"), ("kari", "curry"),
    ("ayam gepuk", "smashed crispy fried chicken"), ("ayam krispy", "crispy fried chicken"),
    ("ayam crispy", "crispy fried chicken"), ("ayam goreng", "fried chicken"), ("ayam bakar", "grilled chicken"),
    ("sotong krispy", "crispy fried squid"), ("udang krispy", "crispy fried prawns"),
    ("telur mata", "a sunny-side-up fried egg"), ("kubis goreng", "stir-fried cabbage"),
    ("nasi lemak", "coconut rice with sambal, anchovies, peanuts and egg"), ("nasi goreng", "fried rice"),
    ("mee goreng", "fried noodles"), ("kangkung goreng", "stir-fried water spinach"),
    ("tauhu", "fried tofu"), ("tempe", "tempeh"), ("ayam", "chicken"), ("sotong", "squid"),
    ("udang", "prawns"), ("ikan", "fish"), ("daging", "beef"), ("kambing", "mutton"), ("nasi", "rice"),
    ("mee", "noodles"), ("goreng", "fried"), ("bakar", "grilled"), ("krispy", "crispy"), ("sup", "soup"),
)


def plain_dish_prompt(name: str, *, set_meal: bool = False) -> str:
    """The last attempt for a key menu photo after text rejections: no menu
    name at all, the dish described in plain English, top-down, with every
    no-text instruction. "Set Panglima Krispy – Ayam Krispy" (set) →
    "crispy fried chicken, served as a set meal with white rice and side
    dishes, top-down food photo …"."""
    words = re.findall(r"[\w'+.-]+", food_dish_subject(name).lower())
    pieces: List[str] = []
    i = 0
    while i < len(words):
        for malay, english in _FOOD_EN:
            n = len(malay.split())
            if words[i:i + n] == malay.split():
                pieces.append(english)
                i += n
                break
        else:
            if pieces:
                pieces[-1] = f"{pieces[-1]} {words[i]}"
            else:
                pieces.append(words[i])
            i += 1
    if not pieces:
        dish = "a plated Malaysian dish"
    elif len(pieces) == 1:
        dish = pieces[0]
    else:
        sides = pieces[1:]
        dish = f"{pieces[0]} with " + (", ".join(sides[:-1]) + " and " + sides[-1] if len(sides) > 1 else sides[0])
    meal = ", served as a set meal with white rice and side dishes" if set_meal else ""
    return (
        f"{dish}{meal}, top-down food photo on a plain table, natural light, "
        "no text, no words, no letters, no numbers, no labels, no logo, no watermark"
    )


#: Side-dish words a brief or item description uses → English, for the
#: set-meal photo. Longest first.
_SIDE_EN: Sequence[Tuple[str, str]] = (
    ("nasi putih panas", "white rice"), ("nasi putih", "white rice"), ("nasi", "white rice"),
    ("tauhu goreng", "fried tofu"), ("tauhu", "fried tofu"), ("tempe goreng", "tempeh"), ("tempe", "tempeh"),
    ("kubis goreng", "fried cabbage"), ("kubis", "cabbage"), ("timun", "cucumber slices"),
    ("telur mata", "a sunny-side-up fried egg"), ("ulam", "fresh ulam greens"), ("sup", "a small bowl of soup"),
    ("kacang", "peanuts"), ("ikan bilis", "anchovies"), ("acar", "pickled vegetables"), ("keropok", "crackers"),
    ("sayur", "vegetables"), ("sambal", "red sambal"),
)
_SERVE_WITH_RE = re.compile(
    r"(?:dihidang(?:kan)?\s+(?:dengan|bersama)|disajikan\s+(?:dengan|bersama)|served\s+with|comes?\s+with|bersama)\s+([^.!\n]+)",
    re.IGNORECASE,
)


def _sides_from(text: str) -> List[str]:
    found: List[str] = []
    low = f" {str(text or '').lower()} "
    for malay, english in _SIDE_EN:
        if re.search(rf"\b{re.escape(malay)}\b", low):
            low = re.sub(rf"\b{re.escape(malay)}\b", " ", low)
            if english not in found:
                found.append(english)
    return found


def _main_portion(name: str) -> str:
    """'Set Panglima Signature – Ayam Gepuk Telur Mata' → 'one piece of
    smashed crispy fried chicken with a sunny-side-up fried egg'."""
    dish = plain_dish_prompt(name).split(", top-down")[0]
    head = dish.split(" with ")[0]
    if re.search(r"\bchicken\b", head) and not head.startswith(("one ", "a ")):
        dish = "one piece of " + dish
    elif re.search(r"\b(squid|prawns|fish|beef|mutton)\b", head) and not head.startswith(("one ", "a ")):
        dish = "one portion of " + dish
    return dish


def set_meal_prompt(name: str, item_description: str = "", business_description: str = "",
                    serving_hint: str = "") -> str:
    """ONE single portion of a set meal, built from the item name and what
    the merchant says comes with it. agp's Signature set came back as a
    whole roast chicken with boiled eggs and its other sets as piles of
    chicken pieces: the photo must show one plate for one person.

    Sides come from the item's own description first, else from the
    brief's 'dihidang dengan …' / 'served with …' phrase; the serving
    style (rattan plate, banana leaf) from the brief or hero prompt when
    they name it. Sent verbatim (not through the dish-name mapping)."""
    main = _main_portion(name)
    main_words = set(main.lower().split())
    sides: List[str] = []
    sources = [item_description]
    m = _SERVE_WITH_RE.search(str(business_description or ""))
    if m:
        sources.append(m.group(1))
    if re.search(r"\bsambal\b", f"{item_description} {business_description}", re.IGNORECASE):
        sources.append("sambal")
    for src in sources:
        for side in _sides_from(src):
            if side not in sides and not set(side.split()) <= main_words:
                sides.append(side)
    if not any("rice" in x for x in sides):
        sides.insert(0, "white rice")
    serving_src = f"{business_description} {serving_hint}".lower()
    plate = "on a rattan plate lined with banana leaf" if ("rotan" in serving_src or "rattan" in serving_src) and (
        "daun pisang" in serving_src or "banana leaf" in serving_src
    ) else ("on a plate lined with banana leaf" if ("daun pisang" in serving_src or "banana leaf" in serving_src) else "on a plate")
    side_text = ", ".join(sides[:-1]) + " and " + sides[-1] if len(sides) > 1 else sides[0]
    return (
        f"{main}, with {side_text}, {plate}, single portion for one person, top-down food photo, "
        "natural light, not a whole roast chicken, not a pile or platter of pieces, "
        "no text, no words, no letters, no numbers, no labels, no logo, no watermark"
    )


def slot_variant(slot_key: Optional[str]) -> int:
    """Which retry scene a slot gets: the hero the first, gallery and menu
    slots the ones after it in turn."""
    m = re.search(r"(\d+)\s*$", slot_key or "")
    return int(m.group(1)) if m else 0


#: How a category's own scene is framed when it stands in for a picture
#: that was refused, one per slot so a gallery does not repeat itself.
_SCENE_FRAMINGS = (
    "wide view of the whole scene",
    "close-up of one detail",
    "seen from a low side angle",
    "a tidy corner of it, shallow depth of field",
)


def plain_scene_prompt(subject: ImageSubject, variant: int = 0) -> str:
    """The category's own scene with no item name and no business text in
    it: the two things the model letters across a picture. ``variant``
    picks the framing (or, for a category with ``retry_clauses``, the
    scene), so each slot of a page gets a different picture."""
    if subject.retry_clauses:
        scene = subject.retry_clauses[variant % len(subject.retry_clauses)]
    else:
        scene = f"{subject.hero_clause}, {_SCENE_FRAMINGS[variant % len(_SCENE_FRAMINGS)]}, simple composition, plain surfaces"
    return with_negative(f"{scene}, nothing written or printed anywhere")


def stricter_prompt(
    prompt: str, subject: Optional[ImageSubject] = None, variant: int = 0, *, named: bool = True,
    item: Optional[str] = None,
) -> str:
    """Second attempt after a failed vision check. It changes what is
    drawn, not only the wording: the picture that was refused came from
    the first prompt, and the same prompt with "no text" added draws it
    again.

    * A category with ``retry_clauses`` gets one of those scenes
      (``variant`` picks it).
    * A slot with no item card to match (``named=False``: a page with no
      item list names its pictures after services read out of the story,
      and the model wrote those names into the picture) gets the
      category's plain scene.
    * An item that is an object (``item_retry_clause``: a garment, a
      product) is drawn again in another presentation, so the card still
      shows the item.
    * Any other item (a service) gets the category's plain scene, in the
      framing of its slot.
    * The hero, and F&B (no subject), keep the first prompt with every
      exclusion; the hero's third attempt is the plain category scene."""
    if subject is not None:
        if subject.retry_clauses or not named:
            return plain_scene_prompt(subject, variant)
        if subject.item_retry_clause and item:
            named_item = scrub_brands(str(item).strip()) or "the item"
            drawn = garment_words(named_item) if subject.key == "clothing" else named_item
            return with_negative(
                f"{subject.item_retry_clause.format(item=drawn)}, nothing written or printed anywhere"
            )
        if item:
            return plain_scene_prompt(subject, variant)
    base = (prompt or "").rstrip()
    if base.lower().endswith(NEGATIVE_PROMPT.lower()):
        base = base[: -len(NEGATIVE_PROMPT)].rstrip().rstrip(",")
    return (
        f"{base}, empty scene with no people at all, no hands, no faces, absolutely no text or lettering "
        f"or numbers or signs anywhere in the image, plain surfaces, {NEGATIVE_PROMPT}"
    )


#: What a prompt carries besides the scene: the exclusions and the line
#: about the business. Neither is something the check should look for.
_SCENE_TAIL_RE = re.compile(
    r",\s*(?:for the business:.*|empty scene with no people at all.*|nothing written or printed anywhere.*|"
    r"simple composition, plain surfaces.*|no text, no (?:letters|words).*)$",
    re.IGNORECASE | re.DOTALL,
)


def requested_scene(prompt: Optional[str]) -> str:
    """The scene a prompt asks for, without its exclusions or the business
    line: what the picture was supposed to be."""
    text = re.sub(r"\s+", " ", str(prompt or "")).strip()
    for _ in range(4):
        shorter = _SCENE_TAIL_RE.sub("", text).strip().rstrip(",")
        if shorter == text:
            break
        text = shorter
    return text[:400]


FOOD_VISION_LABEL = "food or drink for a restaurant, café or bakery"


def expected_subject(subject: Optional[ImageSubject], prompt: Optional[str] = None) -> str:
    """What the image check is told to expect for one picture: the
    category's label AND the scene that picture's own prompt asked for.

    Both come from the same spec as the prompt, so the check cannot ask
    for something the prompt did not draw. A wedding photographer's five
    pictures were drawn as venue scenes and refused for not being "a
    photography studio with equipment or backdrop" (job ea5fff8d): the
    label was written by hand, apart from the clauses. Text, faces and
    food are still judged on their own questions."""
    label = subject.vision_label if subject is not None else FOOD_VISION_LABEL
    scene = requested_scene(prompt)
    if not scene:
        return label
    return f'{label}. This picture was requested as: "{scene}". A picture of that scene matches the category'
