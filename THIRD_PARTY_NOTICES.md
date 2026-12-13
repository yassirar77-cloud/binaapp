# Third-party notices

This file records third-party material used by the site-document
pipeline (`backend/app/services/sitedoc/`, `frontend/src/app/create/konsep/`).
It does not yet cover the rest of the repository.

## Source code

No source code was copied from another project for this pipeline. The
schema, renderer, stylesheet, design directions and tests were written
for BinaApp. Projects such as bolt.diy, Dyad and Puck were not used as a
source of code, assets or branding.

## Fonts

Sites rendered by the pipeline load these families from Google Fonts at
view time (`fonts.googleapis.com` / `fonts.gstatic.com`). The font files
are not stored in this repository.

| Family | Used as | Licence as listed on Google Fonts |
| --- | --- | --- |
| Anton | display | SIL Open Font License 1.1 |
| Big Shoulders Display | display | SIL Open Font License 1.1 |
| Bricolage Grotesque | display | SIL Open Font License 1.1 |
| Fraunces | display | SIL Open Font License 1.1 |
| Instrument Serif | display | SIL Open Font License 1.1 |
| Archivo | display, body | SIL Open Font License 1.1 |
| Plus Jakarta Sans | display, body | SIL Open Font License 1.1 |
| Figtree | body | SIL Open Font License 1.1 |
| DM Sans | body | SIL Open Font License 1.1 |
| Instrument Sans | body | SIL Open Font License 1.1 |

The licence column is from the families' Google Fonts listings and was
not re-checked against each family's licence file when this notice was
written. Before self-hosting any of these fonts, confirm the licence in
the family's own repository and ship its `OFL.txt` with the files.

## Runtime dependencies

The pipeline adds no new dependency. It uses packages the backend and
frontend already depend on (FastAPI, Pydantic, httpx, loguru, Playwright;
Next.js, React, lucide-react, react-hot-toast), each under its own
licence as declared in `backend/requirements.txt` and
`frontend/package.json`.

## Icons

Icons in rendered pages come from the icon set already in
`backend/app/services/sections/render.py`. No icon was added.
