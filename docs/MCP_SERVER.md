# MCP server: build a website from Claude

A merchant connects their BinaApp account to Claude once, then builds and
publishes a site by chatting: "Buatkan website untuk kedai nasi lemak saya".
Claude asks for the details, BinaApp generates the draft, the merchant looks
at a preview link, and Claude publishes it to `name.binaapp.my`.

It is a remote MCP server (Streamable HTTP) mounted inside the existing
backend. Off by default.

| Piece | Where |
|---|---|
| Mounting, routes, draft preview | `backend/app/mcp_server/install.py` |
| Tools and server instructions | `backend/app/mcp_server/server.py` |
| OAuth provider, registration, login page | `backend/app/mcp_server/oauth.py` |
| Signed tokens | `backend/app/mcp_server/tokens.py` |
| In-process calls to the BinaApp API | `backend/app/mcp_server/backend.py` |
| Tests | `backend/tests/test_mcp_server.py` |

## Turning it on

1. Deploy this code (adds the `mcp` package to `requirements.txt`).
2. On the Render backend service set `MCP_ENABLED=true`.
3. If the backend's public URL is not `https://binaapp-backend.onrender.com`,
   set `MCP_PUBLIC_URL` to it (https, no trailing slash). It is the OAuth
   issuer, so it must be exactly the host clients reach.

No migration, no new keys. The log line `🔌 MCP server ready at …/mcp`
confirms it is up; with the flag off every route below returns 404.

## How a merchant connects

**Claude (web, desktop, mobile):** Settings → Connectors → Add custom
connector, with the URL

    https://binaapp-backend.onrender.com/mcp

Claude opens the BinaApp sign-in page; the merchant enters their BinaApp
email and password and approves.

**Claude Code:**

    claude mcp add --transport http binaapp https://binaapp-backend.onrender.com/mcp

then `/mcp` inside Claude Code to sign in.

## Tools

| Tool | What it does | Backend endpoint |
|---|---|---|
| `get_account` | Plan, status, usage against limits | `/api/v1/me`, `/api/v1/subscription/status`, `/usage` |
| `list_websites` | The merchant's sites | `GET /api/v1/websites/` |
| `get_website` | One site (no HTML) | `GET /api/v1/websites/{id}` |
| `check_subdomain` | Is `name.binaapp.my` free | `GET /api/subdomain/check/{name}` |
| `review_brief` | What the brief is missing; questions to ask. Free | `POST /api/generate/listen` |
| `start_website_generation` | Start a draft, with the address (`subdomain`) it will be published on. Uses plan quota | `POST /api/generate/start` |
| `get_generation_status` | Progress, then a preview link, the draft's own address and a page to publish it on | `GET /api/generate/status/{job}` |
| `publish_website` | Put the draft live on its own address. Uses a website slot | `POST /api/publish` |
| `update_whatsapp_number` | Change the WhatsApp number. Free | `PATCH /api/v1/websites/{id}/contact` |

Every tool calls the endpoint the dashboard calls, in-process, with a
five-minute BinaApp token minted for that one call. Plan limits, generation
rate limits, ownership checks, the email-verification gate and the publish
guards therefore apply unchanged; the MCP module decides none of them.

**A draft's own address.** Each new site is published to a subdomain of
its own. The address agreed with the merchant is passed to
`start_website_generation` and saved on the draft
(`websites.requested_subdomain`); `get_generation_status` returns it as
`suggested_subdomain`, with `publish_page_url`
(`/my-projects?publish=<draft id>`), where the merchant can publish the
draft themselves. That dialog offers "Subdomain baharu" (the draft's own
address, the default) or "Ganti laman langsung" (replace one of their live
sites, the default only when a live site has the same business name).
`publish_website` uses the saved address when called without `subdomain`,
and never takes over a live site unless `replace_existing` is set.

Not included yet: image upload (sites are built with AI images or none),
the delivery system, regenerating an existing site, and free-form AI edits.
Those stay in the dashboard.

## Security model

- **Sign-in.** The merchant types their password only on BinaApp's own page
  (`/mcp/login`), which sends it to Supabase Auth exactly as `/api/v1/login`
  does. Claude receives tokens, never the password. The page names the app
  and the host it returns to, cannot be framed, and limits attempts (20 per
  IP and 8 per email in 10 minutes).
- **Separate tokens.** MCP tokens are signed with a key derived from
  `JWT_SECRET_KEY`, not the key itself. An MCP token is refused by
  `/api/v1/*` and by `/api/v1/refresh`; a BinaApp API token is refused by
  `/mcp`. A connected Claude can do what the nine tools do and nothing else.
- **OAuth 2.1.** Authorization code with PKCE (S256) is required. Codes last
  5 minutes and are single use. Redirect URIs must be https, loopback http,
  or an app scheme, and must match the registered one exactly.
- **Jobs.** A job id is only honoured for the merchant who started it;
  another merchant's id reads as "not found". Preview links are signed for
  one job and one merchant, expire after 24 hours, and serve the draft in a
  CSP sandbox with `noindex`.
- **Stateless.** Client ids, codes and tokens are signed tokens; nothing is
  stored. Access tokens last 1 hour, refresh tokens 90 days.

### Known limits

- **No per-user revocation.** A single connection cannot be withdrawn, and
  changing the BinaApp password does not end it. To sign every connected
  Claude out, change `MCP_TOKEN_GENERATION` (any new value) and redeploy.
  Per-user revocation needs a table and is the natural next step.
- **Single-use codes and login limits live in process memory**, like the
  generation rate limits (`services/generation_access.py`): correct for the
  one uvicorn worker Render runs, reset by a restart. PKCE still protects a
  code replayed across a restart.
- **Open client registration.** Any MCP client may register, as the MCP
  spec expects. The protection is the consent page: the merchant sees which
  host they are sent back to before entering a password.

## Trying it locally

    cd backend
    MCP_ENABLED=true MCP_PUBLIC_URL=http://localhost:8000 uvicorn app.main:app --port 8000
    npx @modelcontextprotocol/inspector   # connect to http://localhost:8000/mcp

    pytest tests/test_mcp_server.py
