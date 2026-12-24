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
        item_clause="{item}, salon workstation with the tools for it, chair and mirror, clean modern salon interior",
        verticals=("salon",),
        keywords=("salon", "rambut", "hair", "spa", "kecantikan", "beauty", "facial", "makeup", "bridal", "kuku", "nail", "manicure"),
    ),
    ImageSubject(
        key="barber",
        vision_label="a barbershop (barber chair, clippers, mirror)",
        hero_clause="barbershop interior, leather barber chair, clippers and combs on the counter, mirror, clean and bright",
        item_clause="{item}, barber tools laid out on the counter, barber chair and mirror, clean barbershop interior",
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
        key="workshop",
        vision_label="a repair or service workshop (tools, equipment, workbench, air-conditioner or plumbing parts)",
        hero_clause="service workshop bench with tools and equipment laid out, clean and organised, bright daylight, product photography",
        item_clause="{item}, the tools and parts for it laid out on a clean workbench, product photography",
        verticals=("services", "general"),
        keywords=("bengkel", "workshop", "aircond", "air cond", "air-cond", "paip", "plumbing", "elektrik", "electrical", "repair", "baiki", "servis kereta", "tayar", "mekanik", "renovation", "kontraktor", "pembinaan", "wiring", "cctv"),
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
            "a photographer's or videographer's work or equipment: a wedding, event or portrait scene "
            "(people in silhouette, from behind or at a distance), a decorated venue, details such as "
            "rings, a bouquet or a table setting, or a camera, lights and a backdrop"
        ),
        hero_clause=(
            "the photographer's work: cinematic back-view silhouette composition at golden hour, the people "
            "photographed from behind with their backs to the camera, looking out over an elegant venue, faces "
            "not visible, professional photography"
        ),
        item_clause=(
            "{item}, artistic professional photography, cinematic back-view silhouette and candid detail shots, "
            "any people photographed from behind with their backs to the camera, faces not visible, golden hour lighting"
        ),
        vision_note=(
            "People are what a photographer photographs. A person seen from behind, far away, or as a dark "
            "silhouette whose eyes, nose and mouth cannot be made out does NOT count as a face. A face whose "
            "features can be made out, even in profile or in dim light, DOES count as a face."
        ),
        # A second attempt that asks for "an empty scene" of a silhouette
        # composition came back as a bare sunset sky and a mirror on a wall.
        # The image model also keeps drawing a couple's faces whatever the
        # prompt says, so most first attempts are rejected for a face: each
        # slot falls back to its own scene with nobody in it, and the page
        # keeps its photographs.
        retry_clauses=(
            "an elegant decorated event venue at golden hour, flowers, warm string lights and a laid table, "
            "artistic professional photography, no people",
            "close-up detail photograph of a flower arrangement and table decorations at an event, shallow "
            "depth of field, warm light, artistic professional photography, no people",
            "a decorated event hall with rows of empty chairs, flower arrangements and hanging lights, warm "
            "evening light, artistic professional photography, no people",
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
        hero_clause=(
            "flat-lay of folded garments on a plain surface or a garment on a mannequin, clean studio lighting, "
            "plain unbranded garments, collars closed"
        ),
        item_clause=(
            "flat-lay or mannequin shot of {item}, plain background, clean studio lighting, product photography, "
            "one plain unbranded piece"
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
    ImageSubject(
        key="retail",
        vision_label="retail products on display (product photography)",
        hero_clause="the shop's products arranged on a plain surface, clean studio lighting, product photography",
        item_clause="product photography of {item} on a plain surface, clean studio lighting",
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


def is_fnb_vertical(vertical: Optional[str]) -> bool:
    return (vertical or "").lower() in ("food", "bakery")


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
        score = sum(2 if " " in kw else 1 for kw in subject.keywords if kw in haystack)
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
    ("baju kurung moden", "modern long tunic with a matching long skirt"),
    ("baju kurung kedah", "loose hip-length tunic with a matching long skirt"),
    ("baju kurung", "long-sleeved long tunic with a matching long skirt"),
    ("baju melayu", "men's long-sleeved tunic with matching trousers"),
    ("kebaya labuh", "long fitted long-sleeved blouse with a front opening and a long skirt"),
    ("baju kebaya", "fitted long-sleeved blouse with a front opening and a long skirt"),
    ("kebaya", "fitted long-sleeved blouse with a front opening and a long skirt"),
    ("kurung", "long-sleeved long tunic with a matching long skirt"),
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


def lock_prompt(
    kind: str,
    subject: ImageSubject,
    *,
    item: Optional[str] = None,
    context: Optional[str] = None,
    extra: Optional[str] = None,
) -> str:
    """Build a category-locked prompt: subject clause first, then the item
    and the business context (and any extra composition clause), F&B
    wording scrubbed, negative appended."""
    if kind == "hero":
        body = subject.hero_clause
    else:
        named = scrub_brands((item or "the service").strip()) or "the service"
        drawn = garment_words(named) if subject.key == "clothing" else named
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


def stricter_prompt(prompt: str, subject: Optional[ImageSubject] = None, variant: int = 0, *, named: bool = True) -> str:
    """Second attempt after a failed vision check: an empty scene, nothing
    written anywhere, nobody in frame. A category with ``retry_clauses``
    gets one of those scenes (``variant`` picks it) instead of its first
    prompt emptied of people.

    ``named=False`` is a slot with no item card to match: a page with no
    item list names its pictures after services read out of the story
    ("Pakej Premium"), and the model wrote those names into the picture a
    second time. Such a slot gets the category's plain scene instead."""
    if subject is not None and (subject.retry_clauses or not named):
        return plain_scene_prompt(subject, variant)
    base = (prompt or "").rstrip()
    if base.lower().endswith(NEGATIVE_PROMPT.lower()):
        base = base[: -len(NEGATIVE_PROMPT)].rstrip().rstrip(",")
    return (
        f"{base}, empty scene with no people at all, no hands, no faces, absolutely no text or lettering "
        f"or numbers or signs anywhere in the image, plain surfaces, {NEGATIVE_PROMPT}"
    )
