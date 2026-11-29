# Graphics library

Approved graphics. **Adapt one of these before building anything new.** Each is a plain HTML page
using `../design-system/tokens.css`; `scripts/video/render_graphic.js` turns it into a transparent
ProRes (`.mov`) or VP9 (`.webm`) at any length, or a still with `--still`.

| File | Beat type | Use when the line has | DATA |
|---|---|---|---|
| `hook-title.html` | fullscreen | the hook, first 2 s | `line1`, `highlight`, `line2`, `bg: brand\|none` |
| `stat-card.html` | overlay | one number (price, minutes, count) | `value`, `label`, `note`, `pos: top\|bottom`, `theme: dark\|light` |
| `list-card.html` | overlay | a list of 2–4 things | `title`, `items[]` (items reveal as they are said) |
| `lower-third.html` | overlay | who is talking / which kedai | `name`, `sub` |
| `callout.html` | overlay on B-roll | a thing on a phone screen recording | `label`, `x`, `y` (target point in px) |
| `endcard.html` | fullscreen | always, the last 2–3 s | defaults to the playbook CTA |

Every graphic also takes `dur` (seconds, the beat length) so its exit lands on the cut.

When a new graphic gets approved in a project, copy its HTML here, add a row, and note the project.
