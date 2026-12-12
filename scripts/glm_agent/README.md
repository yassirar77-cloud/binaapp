# BinaApp GLM improvement agent

An autonomous coding agent driven by Z.ai **glm-5.4**. Each run it explores the
repo, picks **one** improvement it judges worth making (bug fix, missing tests,
UX/BM copy, reliability), makes it, runs the project's checks, and — if the
harness verifies it — the workflow opens a pull request. It never merges.

## Run it

- **Automatically:** `.github/workflows/glm-agent.yml` runs daily at 03:17 MYT.
- **On demand:** GitHub → Actions → *GLM improvement agent* → *Run workflow*.
  Optional `focus` steers it (e.g. `delivery tracking bugs`); leave empty to let it choose.
- **Locally:** `ZAI_API_KEY=... python scripts/glm_agent/agent.py --focus "..."`
  (needs a clean working tree; changes are left uncommitted for you).

Setup: add repository secret `ZAI_API_KEY`. Optionally add `GLM_AGENT_GH_TOKEN`
(fine-grained token, contents + pull requests write) so agent PRs also trigger CI.

## Guard rails

| What | How |
|---|---|
| Can't touch sensitive areas | `PROTECTED_PATTERNS`: legal/privacy text, payments/billing, secrets, CI, deploy config, SQL/migrations, dependency manifests, its own code |
| No arbitrary commands | only the named checks in `CHECKS` (ruff, pytest, tsc, next lint, vitest) |
| Small, reviewable changes | ≤ 8 files and ≤ 400 changed lines (`GLM_AGENT_MAX_FILES`, `GLM_AGENT_MAX_LINES`) |
| Harness has the last word | on `finish`, checks for every touched area are re-run; failure is fed back (3 tries), then the run fails with no PR |
| No PR flood | skips the run while 3+ `glm-agent/*` PRs are open |
| No repeats | appends to `JOURNAL.md` in each PR and is shown open agent PR titles |

Tuning env vars: `GLM_AGENT_MODEL` (default `glm-5.4`), `GLM_AGENT_EFFORT`
(`low`/`high`/`max`, default `high`), `GLM_AGENT_MAX_STEPS` (default 60).

## Design watcher

`design_watcher.py` is the agent's eye for design. GLM 5.4, briefed as a design
director, looks at full-page mobile and desktop screenshots of sites BinaApp
generated, scores each on ten criteria (first impression, hierarchy, typography,
colour, layout rhythm, imagery, content design, mobile craft, distinctiveness,
polish) and lists concrete issues. It then steps back and ranks the **systemic**
problems — what the generator itself should do better — by impact over effort.

- **Automatically:** `.github/workflows/design-watch.yml`, Tuesday and Friday.
  It builds the five golden fixture sites fresh, reviews them, posts the report
  as a comment on the issue **"BinaApp design watch"**, and hands the top finding
  to the improvement agent, which may open a PR.
- **On demand:** Actions → *Design watch* → *Run workflow*; add public site URLs
  (e.g. a merchant's `name.binaapp.my`) to review real sites too.
- **Locally:** `ZAI_API_KEY=... python scripts/glm_agent/design_watcher.py --golden-dir backend/golden-out --url https://... --out agent-output`

Screenshots of reviewed pages are sent to Z.ai, as the existing design critique
already does. If the model keys for a live build are missing, the fixture sites
are built offline (no photos) and the reviewer is told so.
