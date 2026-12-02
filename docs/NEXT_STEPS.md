# Current state + backlog

Snapshot of where this project is and what's left to do. Update this file whenever you close or open a work item, so a future reader (human or AI) can pick it up without re-reading commit history.

## What works today

- Full OAuth flow: Claude.ai ↔ Worker ↔ Google Workspace ↔ `@choiz.com.mx` users.
- Seven MCPs behind the gateway (google-ads disabled and DROPPED from queue — see below):
  - **warehouse** (read-only SQL access to the RDS warehouse via `postgres-mcp` wrapped by `supergateway`).
  - **meta-ads** (Choiz fork of `pipeboard-co/meta-ads-mcp`, Node stdio wrapped with `supergateway`). End-to-end verified from claude.ai. Running SHA `6300075` since 2026-04-26 via CI/CD.
  - **facebook** (Choiz fork of `HagaiHen/facebook-mcp-server`, Python stdio wrapped with `supergateway`). First multi-tenant MCP: one image, two containers (`facebook_choiz_mcp` + `facebook_timeless_mcp`) differing only in `FACEBOOK_ACCESS_TOKEN` + `FACEBOOK_PAGE_ID`. End-to-end verified from claude.ai. Running SHA `6418c71` since 2026-04-27 via CI/CD.
  - **instagram** (Choiz fork of `jlbadano/ig-mcp`, Python stdio wrapped with `supergateway`). Multi-tenant: `instagram_choiz_mcp` + `instagram_timeless_mcp`, sharing `FACEBOOK_APP_ID/SECRET`. End-to-end verified from claude.ai. Running SHA `1c01c4d` since 2026-04-27 via CI/CD.
  - **ga4** (Choiz fork at `Choizapp/choiz-ga4-mcp@a0278ff`, FastMCP wrapper around `google-analytics-data v1beta`). Multi-tenant: `ga4_choiz_mcp` (property 337268679) + `ga4_timeless_mcp` (property 507460155), sharing `GA4_SERVICE_ACCOUNT_JSON_B64` (b64 of the reader service-account, decoded by container entrypoint). First MCP with service-account-JSON injection via env. End-to-end verified from claude.ai 2026-04-29. Stateless supergateway after `--stateful` was tried and tripped issue #126. See `project_ga4_deployed_state` and `project_supergateway_stateful_bug126`.
  - **kapso** (remote-proxy) — first MCP wrapped without a container. Gateway proxies `mcp.choiz.com.mx/mcp/kapso/` → `https://app.kapso.ai/mcp` and injects `x-api-key` per-request. claude.ai never sees the key. End-to-end smoke from EC2 (initialize + tools/list + project_info call) passed 2026-04-29 late. Pattern documented in `project_remote_proxy_pattern` memory + the `remoteUpstreams` table in `gateway/src/index.ts`.
  - **google-ads** — DISABLED 2026-04-28 + DROPPED FROM QUEUE 2026-04-29. The container backend works (smoke-tested via curl on EC2; fork pinned at `6fefe68` returns valid responses under 2 KB). Two compounding blockers: (a) under `--stateless`, gRPC connection storm destabilizes the cloudflared tunnel; (b) under `--stateful`, supergateway issue #126 SIGTERMs the child after the first call. Re-enabling requires a deeper fix (native FastMCP HTTP transport, separate host, or a different transport entirely). Image, env vars, and Dockerfile retained for if/when that work happens.

### Operational hardening shipped 2026-04-29

- **EBS root grown 8 GB → 30 GB** (online, no downtime). New `resize-volume.yml` workflow + `EbsResizeGatewayRoot` inline IAM policy. Disk now ~28% used. See `project_ebs_resize_2026-04-29`.
- **monitor-tunnel auto-reboot escalation**. When the SSM-based cloudflared restart returns anything other than `Success` (host fully hung), the workflow now calls `aws ec2 reboot-instances` via the hypervisor. New `EC2InstancePowerManagement` inline IAM policy. The "ops" GitHub label was created so the ops-issue creation actually fires. See `project_tunnel_zombie_continuation_2026-04-29`.
- End-to-end verified from Claude.ai: connector shows Connected, tool calls return results.
- Cloudflare Tunnel + Worker + gateway + MCP container stack is production-shaped (systemd, restart policies, no inbound ports, SSM-only admin).
- **CI/CD live** (deployed 2026-04-26). GitHub Actions builds ARM64 images → pushes to GHCR → SSM pushes `compose.yml` to EC2 + `docker compose pull && up -d`. EC2 no longer builds anything. See [CICD.md](CICD.md).
- Pilot user: `sabruzzini@choiz.com.mx`.

## SSM down 2026-11-17 → 2026-12-02 (RESOLVED)

- **Impact:** no deploys and no Session Manager for 15 days; the MCPs kept serving
  (tunnel and Worker unaffected). Surfaced when the Gmail deploy of #84/#85 failed
  with `Undeliverable`; two reboots did not help.
- **Cause:** the SSM agent is a snap and `snapd.service` was masked + disabled on the
  host (since 2026-04-27, origin unknown), so after snapd's system key changed the
  agent could never start again ("timeout waiting for snap system profiles").
- **Fix (2026-12-02):** snapd unmasked and enabled, snap auto-refresh held, agent
  restarted → Online (agent now 3.3.4793.0). Runbook, break-glass access and host
  rules: [OPERATIONS.md → SSM agent offline](OPERATIONS.md#ssm-agent-offline-deploys-fail-with-undeliverable).
- `host-snapshot` had been logging `ssm_agent: inactive` since install (it checked the
  deb unit name); fixed to check the snap unit and log snapd. Needs a re-install on
  the EC2 to take effect (`host/host-snapshot/README.md`).
- **Open decision:** snaps on the host no longer update by themselves (`hold: forever`).
  Either refresh by hand periodically (`sudo snap refresh`) or lift the hold and
  accept agent restarts at random times.

## OUTAGE 2026-09-11 - MCP revision 2026-07-28 (fleet-wide, IN PROGRESS)

**Symptom:** every `mcp.choiz.com.mx` connector returns "Connection closed" on every tool
call, while the connector still shows as Connected with its full tool list. Third-party
connectors (Figma, Google Calendar) are unaffected.

**Root cause:** MCP protocol revision
[2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/changelog) removed the
`initialize`/`notifications/initialized` handshake, removed protocol-level sessions and the
`Mcp-Session-Id` header, made `server/discover` mandatory, and moved the protocol version
into a `params._meta` envelope. claude.ai switched to it during 2026-09-11 (last successful
tool calls: sheets 15:24, ga4 18:23, warehouse 19:08 UTC). Our images pin `mcp==1.25.0`,
which tops out at 2025-11-25 and answers the new revision with a bare HTTP 400.

The periodic legacy re-handshake still succeeds, which is why the connectors look healthy:
container logs show a recurring `400` as the FIRST request of each reconnect cycle, followed
by a successful `initialize` + `tools/list`.

**Nothing on our side changed.** Containers had been up 2 weeks; the tunnel, gateway, Worker
and RDS all verified healthy during the incident.

**Why it is not a pin bump:** no `mcp` 1.x release speaks 2026-07-28 (verified 1.25.0,
1.27.2, 1.28.1, 1.29.1, 1.30.0 - all cap at 2025-11-25). Support exists only in 2.x, which
renamed `FastMCP` to `MCPServer`; `mcp.server.fastmcp` now raises ModuleNotFoundError.
Upstream `postgres-mcp` deliberately pins `mcp[cli]<2.0` (commit 15c8e333, 2026-08-16) and
its last release is v0.3.0 (May 2025), so it will not fix this for us.

**Done:** `warehouse` migrated to `mcp[cli]==2.2.0` with a bridge shim in
`mcp/warehouse/entrypoint.py` (stand-in `mcp.server.fastmcp` module + transport kwargs,
which moved out of Settings in 2.x). Verified against the live RDS before deploy:
`server/discover` -> `supportedVersions: ["2026-07-28"]`, `tools/call execute_sql` returns
rows on the modern envelope, through the gateway's rewritten `Host: warehouse_mcp:8080`,
and the legacy stateless path still answers `tools/list` without a session.

**Still to do:**

- Migrate the other 15 MCPs the same way. Each needs its own check: the shim assumes the
  server imports `FastMCP` and calls `run_streamable_http_async()`; supergateway-wrapped
  MCPs (meta-ads, facebook, instagram, tiktok, viral-loops) have a different shape.
- Review the Worker for the new Dynamic Client Registration `application_type` requirement
  (SEP-837), and note that DCR itself is now deprecated in favour of Client ID Metadata
  Documents.
- `monitor-worker.yml` never exercises an authenticated tool call, so it stayed green
  through the whole outage. Add a probe that does a real `tools/call`.
- `list_schemas` on warehouse returns ~400 `pg_temp_*` / `pg_toast_temp_*` system schemas.
  Filter them; it is a large useless payload on every call.

## Bajas 2026-09-12 - meta-ads y shopify retirados

Medido en los logs de los contenedores: **cero tool calls en 30 dias** para
`meta_ads_mcp`, `shopify_choiz_mcp` y `shopify_timeless_mcp`. Retirados en
lugar de migrarlos al protocolo 2026-07-28.

- **meta-ads** — completa el plan de deprecacion arrancado el 2026-05-21
  (memoria `project_meta_ads_deprecation_plan`), cuyos pasos 2 y 3 estaban
  vencidos desde junio/julio. Meta publica su MCP oficial en
  `mcp.facebook.com/ads`, ya verificado para la cuenta de Choiz, asi que
  dejamos de mantener el fork `Choizapp/choiz-meta-ads-mcp`.
- **shopify** — los datos de ventas de ambas tiendas ya viven en el warehouse
  (schemas `a` / `a_t`), que es por donde realmente se consultan. El MCP
  envolvia `GeLi2001/shopify-mcp`, un proyecto de terceros, y migrarlo exigia
  pasar el fork al SDK de TypeScript 2.x.

Se elimino de `compose.yml`, del routing en `gateway/src/index.ts`, de los jobs
de `deploy-gateway.yml`, y los directorios `mcp/meta-ads/` + `mcp/shopify/`.
Las imagenes siguen en GHCR si hiciera falta volver atras.

Ademas el deploy pasa a `docker compose up -d --remove-orphans`: sin eso, un
servicio borrado del compose se queda corriendo como huerfano en el EC2 y la
baja es solo de mentira.

## Migracion al protocolo MCP 2026-07-28 - estado 2026-09-12

claude.ai adopto la revision 2026-07-28 el 2026-09-11. Elimina el handshake
`initialize`, elimina las sesiones de protocolo y el header `Mcp-Session-Id`,
hace obligatorio el RPC `server/discover` y mueve la version de protocolo a un
envelope `params._meta`. Ningun release 1.x del SDK la habla: responden HTTP
400 pelado, que el cliente reporta como "Connection closed" en cada tool call.

### Patron de fondo

Los MCPs que sobrevivieron los tres incidentes (este, el rebuild del
2026-08-24 y el de cuota de KV) son los que escribimos nosotros. Los que
rompieron son wrappers de terceros que se auto-pinean a SDKs viejos: Google
capeo `mcp<2` el 2026-07-28, postgres-mcp el 2026-08-16. Cada dependencia de
terceros sin migrar es un outage futuro.

### Migrados (verificados contra credenciales reales, no solo build)

| MCP | Como |
|---|---|
| warehouse | shim de `mcp.server.fastmcp` sobre postgres-mcp |
| powerbi x2, dhl, tiktok-organic, viral-loops, gmail x2 | FastMCP -> MCPServer, transporte a kwargs de `run()` |
| facebook x2, sheets | shim del modulo removido; sheets ademas filtra kwargs del constructor y usa `remove_tool()` publico |
| google-ads | bump a `fastmcp` 4.0.3, la primera standalone sobre mcp 2.x |
| instagram x2 | fork propio migrado en Choizapp/choiz-instagram-mcp#2 |
| ga4 x2 | fork nuevo Choizapp/choiz-google-analytics-mcp (upstream se capeo en `mcp<2`) |
| gsc x2 | puente en `mcp/gsc/entrypoint.mjs`: SDK JS v2 afuera, upstream v1 intacto adentro (2026-10-19) |

Dos patrones utiles que aparecieron:

- Los `Server` de bajo nivel ya no necesitan armar `StreamableHTTPSessionManager`
  a mano: `Server.streamable_http_app()` cablea el session manager, su lifespan
  Y el transporte moderno por request. El armado manual solo da el legacy, asi
  que el server responde 400 al protocolo actual aun con el SDK nuevo.
- Los decoradores (`@server.list_tools()` etc.) se reemplazan por los callbacks
  `on_*` del constructor, que es API de primera clase en 2.x. Un adaptador fino
  traduce (ctx, params tipados) -> Result tipado sin tocar los handlers.

### Retirados por cero uso (medido en 30 dias de logs)

meta-ads, shopify x2. Ver la seccion de bajas mas arriba.

### gsc x2 - migrado 2026-10-19

Quedo caido desde el 2026-09-11 como el resto, y fue el ultimo en migrarse
porque nadie lo uso en 30 dias. Lo destrabo un pedido real: datos del blog
para Timeless. Verificado en vivo antes del fix: `server/discover` contra
`gsc_timeless_mcp` devolvia HTTP 400 "No valid session ID provided".

Ni fork ni reescritura: un **puente** en `mcp/gsc/entrypoint.mjs`.

- Adentro, el `createServer()` del upstream `ahonn/mcp-server-gsc` (SDK v1
  1.26.0, sin tocar) conectado una sola vez a un `Client` v1 por
  `InMemoryTransport`. El handshake 2025 ocurre en el proceso, nunca en la red.
- Afuera, un `Server` de `@modelcontextprotocol/server@2.3.1` servido con
  `createMcpHandler` + `toNodeHandler` de `@modelcontextprotocol/node@2.1.1`.
  Habla 2026-07-28 y atiende 2025 en modo stateless desde la misma factory.
  `tools/list` y `tools/call` reenvian al cliente v1.
- Los errores del upstream (args invalidos, errores de la API de Google) vuelven
  como `isError: true` con el mensaje, no como error JSON-RPC.

**Aislamiento por marca (2026-10-19, segundo PR).** La service account ve las
dos propiedades, y los dos contenedores eran identicos: `gsc-timeless` podia
consultar choiz.com.mx y viceversa. Ahora cada servicio recibe `GSC_SITE_URL`
en `compose.yml`; el puente saca `siteUrl` de todas las tools, lo completa del
lado del servidor, filtra `list_sites` y rechaza cualquier otra propiedad. Sin
`GSC_SITE_URL` el contenedor no arranca. El limite vive en el codigo, no en la
credencial: una service account por propiedad seria la garantia fuerte.

En el mismo PR, `deploy-gateway.yml` deja de reconstruir TODAS las imagenes
cuando cambia solo `compose.yml` (asi se origino el outage del 2026-08-24).
Produccion lee `:latest` y las versiones viven en cada Dockerfile, asi que un
cambio de env no necesita build; el deploy sigue corriendo igual.

Pendiente: `submit_sitemap` es la unica tool que escribe. Evaluar si la sacamos.

Correccion a lo que deciamos antes: SI hay SDK de JS 2.x. El paquete
`@modelcontextprotocol/sdk` sigue en 1.x (1.32.1 topea en 2025-11-25), pero
la linea 2.x se publica como paquetes separados (`server`, `client`, `node`,
`core`), estable desde 2.0.0 (2026-07-27). El endpoint escrito a mano del
repo timeless ya no es la unica salida en TypeScript.

## Not started / next up

Ordered by impact vs. effort.

### 1. Migrate more MCPs off of local `claude_desktop_config.json`

Use [ADDING_AN_MCP.md](ADDING_AN_MCP.md) as the recipe. With CI/CD live, adding a new MCP is now: write a Dockerfile, add a service to `compose.yml`, add a `build-<name>` job to `.github/workflows/deploy-gateway.yml`, push. No on-EC2 work.

Agreed queue (see migration-order memory):

- [x] **meta-ads** — done end-to-end, including the trailing tool-description deploy.
- [x] **facebook** (choiz + timeless tenants) — done 2026-04-27. First multi-tenant MCP. Choizapp/choiz-facebook-mcp pinned at `6418c71`.
- [x] **instagram** (choiz + timeless) — done 2026-04-27. Choizapp/choiz-instagram-mcp pinned at `1c01c4d`. Surfaced a new failure mode: claude.ai rejects streamable-http tool results above ~2-3 KB ("Error occurred during tool execution" with no server-side trace). Fix shipped in the fork: strip CDN URL query strings + compact JSON.
- [~] **google-ads** — DROPPED from the queue 2026-04-29. Backend kept (fork `6fefe68`, image in GHCR, env vars in `.env`) but service stays commented in `compose.yml`. Re-enable requires a transport rethink (native FastMCP HTTP, separate host, etc.) — out of scope for this migration pass.
- [x] **ga4** (choiz + timeless) — done 2026-04-29. Choizapp/choiz-ga4-mcp pinned at `a0278ff`. First MCP with service-account JSON injection via env (b64 + custom entrypoint). Surfaced two new failure modes: supergateway `--stateful` trips bug #126 under claude.ai, AND default FastMCP indent=2 + permissive limits bust the payload ceiling. Both fixed in fork (compact JSON, lower default limit, slim schema tools) and Dockerfile (drop `--stateful`).
- [x] **gsc** (choiz + timeless) — done 2026-04-29. Public package `mcp-server-gsc`, no Choiz fork. Reuses GA4 service-account JSON via compose alias. Two identical containers; tenant separation purely slug-based.
- [x] **kapso** — done 2026-04-29 late. First **remote-proxy** MCP: gateway-only proxy to `https://app.kapso.ai/mcp` with `X-API-Key` injection. NO container, NO Dockerfile, NO CI build job; only `gateway/src/index.ts` + `compose.yml` env + `.env`. See `project_remote_proxy_pattern` and `project_kapso_deployed_state` memories. **Split per-project 2026-05-22**: Kapso API keys are project-scoped, so `/mcp/kapso` (OTP) was retired and replaced with one slug per project — `kapso-choiz-sales`, `kapso-choiz-support`, `kapso-timeless-sales`, `kapso-timeless-support`. **Affiliates project added 2026-09-15**: `kapso-affiliates` (Kapso project "Choiz (Affiliates)"; no brand prefix, breaking the kapso-<brand>-<role> convention). Route + `KAPSO_API_KEY_AFFILIATES` are wired; the slug only registers once the key is appended to the EC2 `.env`.
- [~] **posthog** — DROPPED. Anthropic shipped a native PostHog connector in claude.ai; no need to wrap.
- [~] **tiktok-ads** — DEFERRED. Choiz is not currently running paid TikTok ads, so the migration is parked until that activity resumes.
- [ ] **tiktok-organic** — possible candidate. Status of the local config unknown (Santi unsure if it currently works). Verify before queueing.
- [ ] **power-bi** — Santi flagged this as a priority on 2026-04-29 EOD: he wants Power BI usable from a Claude Code routine without Power BI Desktop being open. The `powerbi-modeling-mcp` we use today is local-bound (talks to localhost XMLA on Desktop). The right path is service-principal + Power BI Service XMLA endpoint (headless, server-side refresh token). Not a 1-hour task; needs an MCP that can target the Service endpoint, plus an Azure AD app registration. Research pending.
- [ ] **google-ads** — last and conditional. Two compounding blockers (stateless tunnel storm + stateful supergateway #126). If revisited, **evaluate swapping the fork for a different google-ads MCP** rather than fighting the same one.
- [~] **gmail** — PR #56, awaiting merge (see §5 below). Read-only access to `hola@choiz.com.mx` + `hi@gotimeless.ai`, one connector per mailbox: `/mcp/gmail-choiz` + `/mcp/gmail-timeless`. Not a migration off a local config — the native claude.ai Gmail connector cannot cover two accounts, which is why this exists.

For each one, decide whether it belongs on the gateway:

- **Yes**: talks to a network service (APIs, databases, SaaS) and could be useful to more than one person.
- **No**: needs local filesystem access or per-user credentials that can't be centralized. Leave those in the user's desktop config.

### 2. Team rollout

Once at least 3-4 useful MCPs are on the gateway:

- Write a short internal doc (Notion page) with screenshots of:
  - Claude.ai Settings → Connectors → Add custom connector.
  - The URL format.
  - The Google sign-in step.
  - What each connector does and what data it can see.
- Pilot with 2-3 early adopters from the data team for a week.
- Open rollout to the 15 people on Team plan.

### 2.5. Pre-GA4 structural hardening — STATUS as of 2026-04-29 EOD

The three items in the original plan resolved like this:

- **(C) EC2 disk 8 GB → 30 GB** ✅ done 2026-04-29 (commit `14055a8`).
  Online resize via the new `resize-volume.yml` workflow + scoped IAM
  policy. Disk now ~28% used. See `project_ebs_resize_2026-04-29` memory.
- **(A) Response shrinker** — NOT built as a generic gateway layer.
  Instead each fork ships compact JSON output (the ga4 fork added a
  `_pack()` helper that does `json.dumps(..., separators=(',', ':'))`).
  Acceptable for the queue. If patching the same shape into N more
  forks gets tedious, revisit the generic layer.
- **(B) supergateway stateful migration** — ATTEMPTED, FAILED, ABANDONED.
  Stateful trips supergateway issue #126 under claude.ai's two-stream
  pattern (SSE conflict → SIGTERM child). See
  `project_supergateway_stateful_bug126` memory. The next-level fix
  is migrating each MCP server to native FastMCP HTTP transport (drop
  supergateway entirely). Not done; deferred to a calmer day.

Additionally, NOT in the original plan but shipped today as durable
hardening:

- **monitor-tunnel auto-reboot** — when SSM-based cloudflared restart
  fails (host hung), escalate to `ec2:RebootInstances` via the
  hypervisor. New `EC2InstancePowerManagement` inline policy. The
  manual-reboot fire-drill is now automated. See
  `project_tunnel_zombie_continuation_2026-04-29`.

Pre-deploy checklist for new MCPs (folded into `ADDING_AN_MCP.md` —
update if anything below is missing):
- Stay on default `--stateless` until issue #126 is closed upstream.
- Compact JSON output (`json.dumps(..., separators=(',', ':'))`) on
  every tool return.
- Default tool `limit` parameters small (≤10 for query-style tools).
- `mem_limit` + `pids_limit` per service from day one.
- Smoke test under load FROM the EC2 (curl) before connecting from
  claude.ai. Watch tunnel `/healthz` externally for ~10 min after.

### 3. Nice-to-have hardening

Not blocking, but worth doing eventually:

- **Dedicated Postgres role**: create `mcp_gateway_ro` (instead of reusing `warehousereadonly`), tagged with `application_name = 'mcp_gateway'` so audit logs can separate MCP traffic from everything else.
- **Per-user query attribution**: have the gateway inject `SET application_name = '<user_email>'` before each connection. Requires switching from `postgres-mcp` to a fork or a small shim; not trivial.
- **Structured logs**: the gateway currently `console.log`s; pipe to Cloudwatch via the SSM agent or a sidecar for searchable history.
- **Rate limiting**: a user hammering the warehouse via Claude.ai could DoS it. Add a per-user token bucket in the Worker (Cloudflare has durable objects for this).
- **Slim down the EC2 repo clone**: now that CI/CD pushes `compose.yml` via SSM, the rest of the repo on EC2 (`gateway/`, `mcp/`, `docs/`, etc.) is unused at runtime. Could be pruned to just `compose.yml` + `.env` for clarity.
- **Image rollback ergonomics**: `:latest` is convenient but rollbacks require knowing the old SHA. Could add a small script that lists recent SHAs in GHCR and pins one in `.env` via `IMAGE_TAG`.
- **Secondary maintainer**: document who the backup maintainer is so this doesn't single-thread on one person.
- **Cloudflare blast-radius hardening** (opened 2026-06-26 after the worker-wipe outage): the `CLOUDFLARE_API_TOKEN` used by CI has `Workers Scripts:Edit`, which can also **delete** the Worker — a single leaked/misused token (or dashboard access) can take down every connector, as happened on 2026-06-26 (Worker deleted manually, no GH/CI trace; cause never attributed). To do: (a) review who has Cloudflare account access and which API tokens exist + their scopes; (b) consider splitting a tighter deploy token (or Workers "deploy-only" where possible); (c) document in `OPERATIONS.md` that the master copy of every Worker secret lives in **GitHub Actions Secrets + Vaultwarden** (Cloudflare and Vercel "Sensitive" vars are NOT readable back). See `project_worker_route_detach_2026-06-26` memory.

### 4. Known pending decisions

- Which Postgres role does `warehouse_mcp` use? (currently: whatever `WAREHOUSE_DATABASE_URL` in the EC2 `.env` points to — check it's read-only).
- Do we want to retain MCP call audit logs beyond the Worker's 100-event in-memory buffer?
- Do we enable Cloudflare Access on top of OAuth for extra defense in depth? (adds friction, but gets us SSO-aware network ACLs).

### 5. Gmail MCP — scaffolded 2026-08-24, NOT yet active

(Since 2026-12-02 also attachment contents and drafts — see "Write surface"
below.) Read access to the two shared inboxes (`hola@choiz.com.mx`,
`hi@gotimeless.ai`) at one slug per mailbox: `/mcp/gmail-choiz` and
`/mcp/gmail-timeless`, one claude.ai connector each. Code, compose service, CI job
and env template are in; what is missing is Google-console work that cannot be
automated from this repo.

**Why it exists at all.** claude.ai's native Gmail connector authenticates as the
signed-in user, one Google account per connector, and the same connector cannot
be added twice. Cross-mailbox questions therefore need a server-side MCP holding
one credential per mailbox.

**Dead ends, recorded so nobody re-walks them:**

- *Gmail delegation* (Settings → Accounts → Grant access) works only in the Gmail
  web UI. The API's `userId=me` is the caller's own mailbox; delegated mailboxes
  are invisible to it.
- *An External OAuth app.* `gmail.readonly` is a Google **restricted** scope:
  External ⇒ formal verification plus a CASA security assessment. External apps
  left in "Testing" also hand out refresh tokens that expire after 7 days. Hence
  User type = **Internal**, which needs one GCP project per Workspace org.
- *Google Vault API* can genuinely search across mailboxes, but it is eDiscovery:
  asynchronous, Business Plus/Enterprise only, and a wider grant than this needs.

**Why per-mailbox refresh tokens and not a service account with domain-wide
delegation.** DWD would make one container able to read *every* mailbox in
choiz.com.mx and gotimeless.ai — HR, legal, clinical — to save a couple of
logins. A token minted while signed in as the shared inbox reads exactly that
inbox. Revisit only past **~6 mailboxes**, where the per-mailbox login tax starts
to outweigh the blast radius; at that point the migration is a new SA, its client
ID authorized in each tenant's Admin Console with `gmail.readonly`, and swapping
`Credentials(...)` for `service_account.Credentials.with_subject(email)` in
`mcp/gmail/entrypoint.py`. Nothing else in the design changes — the account map,
tools and payload trimming are auth-agnostic.

**One connector per mailbox** — `gmail_choiz_mcp` + `gmail_timeless_mcp` from one
image, the same shape as facebook / instagram / ga4 / gsc / powerbi.

This reverses an earlier call in this same PR. The first design used a single
slug `/mcp/gmail` with an `account` argument, on the reasoning that two
connectors cannot answer a cross-mailbox question. **That reasoning was wrong:**
with both connectors enabled, Claude simply calls both in one turn; all that is
lost is the server-side merge-and-sort, which is cosmetic. Weighed against that,
per-mailbox containers buy real isolation — `gmail_timeless_mcp` is handed only
the timeless credentials, so it cannot read the Choiz inbox even given a code
bug — plus independent allowlists per mailbox and the house convention. The
multi-mailbox mode still exists in the image and is exercised by tests; we just
do not deploy it.

**A per-user allowlist on the gateway** (`GMAIL_CHOIZ_ALLOWED_EMAILS` /
`GMAIL_TIMELESS_ALLOWED_EMAILS`, new `slugAllowlists` table in
`gateway/src/index.ts`) — the first in this gateway. Every other slug is open to
any user in `ALLOWED_EMAIL_DOMAINS`; for shared mailboxes that default would let
any employee who learns the URL read them. Fails closed: empty env ⇒ 403 for
everyone plus a boot warning. Two independent lists so the mailboxes can have
different readers. The mechanism is reusable for any future sensitive slug.

**Write surface: drafts only, never send (2026-12-02).** The original design was
read-only. A shared inbox is attacker-controllable content — anyone can email
`hola@` text engineered to read as instructions — so what the tools can *do* is
what bounds a prompt injection. The threat model was redone when attachments
and drafts were added:

- `read_attachment` returns attachment contents as text (PDF text layer, DOCX,
  plain text) or, for photos and scanned PDFs, as a few small JPEGs under a byte
  budget. Read-only; needs only `gmail.readonly`. Attachments are addressed by
  MIME `part_id` because Gmail's `attachmentId` is not stable between fetches.
- `create_draft` / `update_draft` / `delete_draft` need `gmail.compose` AND
  `GMAIL_<KEY>_ALLOW_DRAFTS=true` (dhl/sheets kill-switch pattern: off ⇒ the
  tools are removed at import). Replies thread correctly (`threadId` plus
  `In-Reply-To`/`References`). Drafts carry an `X-Choiz-Gmail-MCP: draft` header
  and the MCP refuses to edit or delete any draft without it, so a person's
  hand-written drafts are never touched.
- **No send.** `gmail.compose` would technically allow `drafts.send` /
  `messages.send`; there is no tool for it, and the Dockerfile fails the build
  if `entrypoint.py` ever contains a send/insert/import call. The worst an
  injection can do is leave a draft that a person reads before pressing Send.
  Adding a send tool means redoing this threat model again, and only on an
  explicit ask.
- Token scopes are read live from Google's tokeninfo, and credentials refresh
  without a `scope` parameter, so an old read-only token keeps serving reads
  and the draft tools just answer "re-mint with gmail.compose". Re-minting is
  `/opt/reauth.py` on the EC2 (docs/OPERATIONS.md).

**To activate:**

1. Confirm whether `gotimeless.ai` is a secondary domain of the Choiz Workspace
   (Admin Console → Account → Domains). Same tenant ⇒ one GCP project and one
   OAuth client covers both mailboxes; separate tenants ⇒ one per org. The env
   layout is per-mailbox, so the code is identical either way.
2. Per org: GCP project with Gmail API enabled, consent screen User type =
   Internal, OAuth client of type "Desktop app", and mark the app **Trusted** in
   Admin Console → Security → API controls (restricted scopes are blocked by
   default; the symptom is a 403 at tool-call time, not at consent time).
3. Run `mcp/gmail/mint_token.py` once per mailbox from a laptop, signed in **as
   the shared inbox**. Paste the four printed lines into the EC2 `.env`.
4. Set `GMAIL_CHOIZ_ALLOWED_EMAILS` + `GMAIL_TIMELESS_ALLOWED_EMAILS`, restart
   the stack, and check `docker compose logs gmail_choiz_mcp gmail_timeless_mcp`
   for `auth ok` in each.
5. Add BOTH connectors in claude.ai: `https://mcp.choiz.com.mx/mcp/gmail-choiz/`
   and `https://mcp.choiz.com.mx/mcp/gmail-timeless/`.

Until step 3 each container is healthy but empty on purpose — a mailbox with no
credentials is skipped with a warning and every tool returns `not_configured`,
rather than crashlooping on the shared EC2. A mailbox
with *some* of its four vars set is a hard startup failure, since silently
serving one inbox when the operator believes two are live is the worse outcome.

**Open decision, deliberately left to Santi:** if `hola@` carries patient
correspondence, this pipes PHI into claude.ai. Not a technical blocker and not
treated as one, but it is a data-governance call that should be made before the
connector goes live, not after.

## Glossary

- **MCP** — Model Context Protocol. The protocol Claude uses to call external tools and fetch data.
- **DCR** — Dynamic Client Registration. OAuth extension that lets Claude.ai register itself with our Worker without us creating a client by hand.
- **Streamable HTTP transport** — The MCP transport Claude.ai uses. Single HTTP endpoint, POST for messages, optional GET for server-initiated streams. Introduced in the 2025-03-26 MCP spec.
- **SSE transport** — Older MCP transport. Two endpoints: GET `/sse` (long-lived stream) + POST `/messages/?session_id=X`. We only use it inside the container; `supergateway` translates it.
- **supergateway** — A Node CLI by supercorp that wraps an MCP server in a chosen transport. We use it to expose stdio MCPs as Streamable HTTP.
- **Worker** — A Cloudflare serverless function. Runs JS at the edge in every Cloudflare datacenter. Our Worker handles OAuth and proxies `/mcp/*` to the tunnel.
- **Tunnel** — Cloudflare's outbound-only reverse proxy. The `cloudflared` daemon on the EC2 opens an outbound connection to Cloudflare; incoming traffic is routed over that connection. No inbound ports needed.
- **SSM** — AWS Systems Manager Session Manager. IAM-authenticated shell into EC2, no SSH keys, no open port 22.
- **GHCR** — GitHub Container Registry (`ghcr.io`). Where CI/CD pushes built images, scoped to the `Choizapp` org.
- **OIDC** (in CI context) — OpenID Connect. Lets GitHub Actions assume an AWS IAM role without long-lived AWS keys.
