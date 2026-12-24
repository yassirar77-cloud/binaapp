# Privacy policy correction: Stability AI (DRAFT for the owner's review)

Status: **draft only. Nothing in this file is live.** The policy pages
(`frontend/src/lib/legal/policy-content-bm.ts`, `policy-content-en.ts`) and
the Terms of Service were not changed. Review the wording below, then ask
for it to be applied (or apply it yourself) in a separate change.

Checked against the code on `main` on 24 Dec 2026.

## 1. What the code does today

**Stability AI is not called when a website is built.** Every AI image
comes from Z.ai (Zhipu AI) and is then stored on Cloudinary.

| Evidence | Where |
|---|---|
| The image provider is fixed to Z.ai; the old provider switch is no longer read | `backend/app/services/ai_service.py`, `image_provider()` (about line 114) |
| The single-image function calls Z.ai only and never falls back | `ai_service.py`, `_generate_image()` (about line 2513) |
| The Stability function still exists but nothing calls it | `ai_service.py`, `_generate_stability_image()` (about line 2137) |
| Tests assert Stability is never called, even when its key is set | `backend/tests/test_zai_image_generation.py` |
| `step_timings.stability_images` is only an old name: the timer wraps the Z.ai image step | `ai_service.py`, about lines 10188 and 10208 |

**Old code that could still call Stability if its key is set.** None of it is
reached from the current website. It was not deleted (out of scope here).

| Old path | Reachable? |
|---|---|
| `POST /api/generate-simple` in `backend/app/main.py` (about line 1635), through `generate_all_images()` | The route is still served, but no page calls it. It needs a signed-in caller. |
| `run_website_generation()` in `backend/app/main.py` (about line 816) | No caller. |
| `backend/app/api/simple_generate.py` | Not mounted in the app. |
| `ai_service.get_product_image()`, `ai_service.generate_image()`, `backend/app/services/stability_service.py` | No caller. |
| `frontend/src/app/api/generate/route.ts` (a Next.js route on Vercel) | Only used by the old `/dashboard/create` and `create/page-v2.tsx` code, which the site does not link to. |

So the statement "we no longer send anything to Stability AI" is true for
the product as customers use it. To make it true with no exceptions, remove
`STABILITY_API_KEY` from Render and from Vercel (see section 5). With no
key, every path above skips Stability.

**Providers the code really sends data to** (from the base addresses in the
code):

| Provider | Place | Used for | Where in code |
|---|---|---|---|
| Z.ai / Zhipu AI | People's Republic of China | Website design plan, HTML and copy; **all AI images**; design critique; fallback for image checks; hero video when that provider is selected | `ai_service.py`, `zai_video_service.py` |
| DeepSeek | People's Republic of China | Website generation fallback, chatbot, dispute analysis | `ai_service.py`, `api/chatbot.py`, `dispute_service.py` |
| Qwen / Alibaba Cloud International | Singapore | Checks on generated images, page visual check, voice to text, reading a menu photo, upload moderation, hero and mascot video (default video provider) | `ai_service.py`, `visual_gate.py`, `voice_transcribe.py`, `menu_ocr.py`, `image_moderation_service.py`, `zai_video_service.py` |
| Anthropic | United States | Support email and dispute analysis | `ai_email_support.py`, `dispute_service.py` |
| Cloudinary | United States / global | Stores and serves every image and clip | `ai_service.py` |

## 2. Proposed wording: Privacy Policy (Bahasa Malaysia, the authoritative version)

File: `frontend/src/lib/legal/policy-content-bm.ts`.

**(a) Ringkasan 1-Minit, line 86.** Remove "Stability AI" from the list:

> - **Kepada siapa kami dedahkan:** Pembekal infrastruktur (Supabase, Render, Vercel, Cloudinary), pemproses pembayaran langganan (ToyyibPay), dan pembekal AI (DeepSeek, Z.ai/GLM, Qwen/Alibaba Cloud, Anthropic Claude). Kami **tidak menjual** data anda kepada sesiapa.

**(b) Seksyen 6, jadual pembekal AI, row "Penjanaan Imej Menu / Hero"
(about lines 293 to 301).** Replace the row with:

| Field | Proposed text |
|---|---|
| feature | Penjanaan Imej Menu / Hero |
| vendor | Z.ai / Zhipu AI (model imej) |
| region | Republik Rakyat China |
| dataSent | Prompt teks visual sahaja, dibina daripada jenis perniagaan dan nama item anda (contohnya: "nasi lemak dengan sambal") |
| piiRisk | safe |
| piiNote | Tiada foto dan tiada data customer dihantar. Nama item yang anda taip menjadi sebahagian daripada prompt |
| consentStatus | Persetujuan tersirat semasa memulakan penjanaan |

If you want the row to match the others, add the image model's name in
brackets after the vendor: the policy's own Z.ai note in Section 6 already
names it.

**(c) Seksyen 6, "Nota mengenai Z.ai (GLM)" (line 274) and Seksyen 16 (d)
(line 1004).** Images are no longer optional on Z.ai. Delete the words
", di mana ia diaktifkan" (line 274) and " jika diaktifkan" (line 1004)
that follow the image model's name.

**(d) Seksyen 16 (c) Amerika Syarikat (line 995).** Delete the line:

> - Stability AI — penjanaan imej AI;

**(e) Riwayat Perubahan, version 3.1.** Add one entry, and set
`lastUpdated` to the date it goes live:

> PEMBETULAN ([tarikh]) — Stability AI (Amerika Syarikat) tidak lagi digunakan. Semua imej janaan AI kini dihasilkan oleh Z.ai / Zhipu AI (Republik Rakyat China), pembekal yang telah didedahkan dalam Seksyen 6 dan 16. Baris Stability AI dalam jadual pembekal AI dan dalam senarai pemindahan data merentas sempadan telah dibuang. Kesannya: prompt imej (teks sahaja, tanpa foto) kini diproses di Republik Rakyat China dan bukan lagi di Amerika Syarikat (Seksyen 6, 16).

## 3. Proposed wording: Privacy Policy (English translation)

File: `frontend/src/lib/legal/policy-content-en.ts`.

**(a) 1-Minute Summary, line 35.**

> - **To whom we disclose:** Infrastructure providers (Supabase, Render, Vercel, Cloudinary), the subscription payment processor (ToyyibPay), and AI providers (DeepSeek, Z.ai/GLM, Qwen/Alibaba Cloud, Anthropic Claude). We **do not sell** your data to anyone.

**(b) Section 6, AI provider table, row "Menu / Hero Image Generation"
(about lines 242 to 250).**

| Field | Proposed text |
|---|---|
| feature | Menu / Hero Image Generation |
| vendor | Z.ai / Zhipu AI (image model) |
| region | People's Republic of China |
| dataSent | Visual text prompt only, built from your business type and item names (e.g., "nasi lemak with sambal") |
| piiRisk | safe |
| piiNote | No photograph and no customer data is sent. The item names you type become part of the prompt |
| consentStatus | Implicit consent when initiating generation |

**(c) Section 6 "Note on Z.ai (GLM)" (line 223) and Section 16 (d)
(line 953).** Delete ", where enabled" (line 223) and " where enabled"
(line 953) after the image model's name.

**(d) Section 16 (c) United States (line 944).** Delete the line:

> - Stability AI — AI image generation;

**(e) Changelog, version 3.1.** Add:

> CORRECTION ([date]) — Stability AI (United States) is no longer used. All AI-generated images are now produced by Z.ai / Zhipu AI (People's Republic of China), a provider already disclosed in Sections 6 and 16. The Stability AI row in the AI provider table and in the cross-border transfer list has been removed. The effect: image prompts (text only, no photographs) are now processed in the People's Republic of China instead of the United States (Sections 6, 16).

## 4. The Terms of Service name Stability AI too

Same correction, same reason. `terms-content-bm.ts` / `terms-content-en.ts`:

| BM line | EN line | Change |
|---|---|---|
| 205 | 133 | Definition of "Pembekal AI" / "AI Provider": replace "Stability AI" with "Z.ai / Zhipu AI" (the list currently omits Z.ai) |
| 785, 804 | 713, 732 | Remove "Stability AI, " from the two provider lists |
| 994 | 922 | Remove "Stability AI, " from the list of providers whose terms apply to AI output |
| 1233 to 1238 | 1161 to 1166 | Delete the "Stability AI" row of the third-party services table (the Z.ai row is already there) |
| 1702 | 1630 | Leave as is: it is the history of an earlier version |

## 5. What you need to decide or do

1. **Is this a "material" change?** Section 21 of the policy gives "a
   change in AI providers" as its example of a material change and promises
   notice by email, dashboard notice or in-app notice. Removing a provider,
   with image prompts now processed in China instead of the United States,
   fits that example. Decide whether to send that notice when the
   correction goes live. This is a legal judgement, not a code one.
2. **Remove `STABILITY_API_KEY`** from the Render service and the Vercel
   project if it is still set, so no old path can reach Stability. I did
   not look at or change any environment variable.
3. Choose the date for the changelog entry and `lastUpdated`.

## 6. Other gaps noticed while checking (not asked for, not changed)

These are outside the Stability question. They are listed so you can decide
whether the same correction should cover them. Each needs a closer read
before wording is written.

- **Hero video provider.** The policy says hero video clips are made by
  Z.ai video models in China. In the code the default video provider is
  Alibaba Cloud (Singapore); Z.ai is used only when `HERO_VIDEO_PROVIDER`
  is set to `zai` (`backend/app/services/zai_video_service.py`, about line
  93). Check which one production uses.
- **Uploaded photos and vision models.** Section 6A (c) says your uploaded
  photographs are not sent to an AI provider except for photo-to-video. The
  code sends an uploaded menu-board photo to a vision model to read the
  items ("Baca menu dari gambar", and automatically when no items were
  typed: `backend/app/services/menu_ocr.py`). It also sends each photo
  picked on the create page, in the assets manager and in chat to Qwen for
  a safety check before upload (`frontend/src/utils/imageModeration.ts`,
  `backend/app/api/v1/endpoints/moderation.py`,
  `backend/app/services/image_moderation_service.py`).
- **Voice input** is already disclosed (23 December 2026 update); no change
  needed.
