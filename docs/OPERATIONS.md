# Operations runbook

Day-2 operations for the MCP gateway. Written so someone who did not set it up can keep it running.

## Access to the EC2

All admin access is over AWS SSM Session Manager. No SSH, no bastion, no VPN.

- AWS console → EC2 → select the instance tagged `choiz-mcp-gateway` → **Connect** → Session Manager → Connect.
- From the AWS CLI: `aws ssm start-session --target <instance-id>`.

The SSM user is `ssm-user`. The repo lives at `~/choiz-mcp-gateway`.

If SSM itself is down (deploys fail, Session Manager will not connect), see
[SSM agent offline](#ssm-agent-offline-deploys-fail-with-undeliverable) for the
break-glass path and the known cause.

## Daily / weekly checks

Nothing is strictly required, but if you want to peek:

```bash
# Stack health
cd ~/choiz-mcp-gateway && docker compose ps

# Recent logs for each service
docker compose logs gateway       --tail=50
docker compose logs warehouse_mcp --tail=50

# Cloudflare Tunnel
sudo systemctl status cloudflared --no-pager

# Worker health from outside
curl -i https://mcp.choiz.com.mx/
curl -i https://tunnel.choiz.com.mx/healthz
```

The Worker has observability enabled; logs also live in the Cloudflare dashboard under Workers → `choiz-mcp-worker` → Logs.

## Deploying a change

### Gateway or MCP containers

```bash
git push origin master
```

That's it. GitHub Actions builds the changed images on `linux/arm64`, pushes them to GHCR, and runs `docker compose pull && up -d` on the EC2 via SSM. Watch the run at https://github.com/Choizapp/choiz-mcp-gateway/actions. End-to-end takes ~5-15 min depending on which images rebuild (meta-ads is the slowest under QEMU).

See [CICD.md](CICD.md) for the full pipeline reference, secrets/role setup, and rollback procedure.

If CI/CD is unavailable and you need to deploy by hand from the EC2:

```bash
# Edit /home/ssm-user/choiz-mcp-gateway/compose.yml inline if needed
cd /home/ssm-user/choiz-mcp-gateway
sudo docker compose pull
sudo docker compose up -d
sudo docker compose ps
```

This pulls the latest `:latest` image from GHCR. Works as long as `docker login ghcr.io` is still cached as root.

### Cloudflare Worker

CI/CD also handles this — push any change under `worker/**` to `master` and `.github/workflows/deploy-worker.yml` runs `wrangler deploy`. Manual fallback from your laptop:

```bash
cd worker
npx wrangler deploy
```

### Cloudflare Tunnel config

Edits the tunnel's ingress rules. The service reads `/etc/cloudflared/config.yml`, not the user home version, so:

```bash
sudo nano /etc/cloudflared/config.yml
cloudflared tunnel ingress validate
sudo systemctl restart cloudflared
sudo systemctl status cloudflared --no-pager
```

## Tailing Worker logs in real time

```bash
cd worker
npx wrangler tail --format pretty
```

Great for debugging `/authorize` / `/token` issues from the outside.

## Rotating secrets

### WORKER_SHARED_SECRET

This secret must match on both sides: the `.env` on the EC2 AND the Worker's secret.

1. Generate a new value: `openssl rand -hex 32`.
2. On the EC2:
   ```bash
   nano ~/choiz-mcp-gateway/.env           # update WORKER_SHARED_SECRET
   docker compose up -d                    # picks up the new env
   ```
3. From your laptop in `worker/`:
   ```bash
   npx wrangler secret put WORKER_SHARED_SECRET
   # paste the same value
   npx wrangler deploy
   ```
4. There will be a window of seconds where one side has the new value and the other doesn't — requests in that window will 401. Plan accordingly.

### GOOGLE_CLIENT_SECRET

Rotated in Google Cloud Console (Credentials → your OAuth client → Rotate). Then:

```bash
cd worker
npx wrangler secret put GOOGLE_CLIENT_SECRET
npx wrangler deploy
```

Connected users keep working until their next `/authorize` round-trip (they hold a bearer token issued by us, not Google).

### WAREHOUSE_DATABASE_URL

Same pattern — edit `.env` on the EC2, `docker compose up -d`. Only `warehouse_mcp` needs restarting.

### Gmail: re-authorize a mailbox (turn drafts on, rotate, or roll back)

The gmail containers hold one refresh token per shared mailbox. Re-mint it
**on the EC2** with `/opt/reauth.py` (shipped in the gmail image, stdlib only):
the client secret stays in `.env` and the new token is written straight back
into `.env`, so neither is ever copied to a laptop, the clipboard or a chat.
Do NOT use `run-ssm.yml` for this — it is interactive, and that workflow's
inputs are visible in the Actions log.

You need: a Session Manager shell on the EC2, and a browser where you can sign
in **as the shared mailbox** (`hola@choiz.com.mx` → `--account choiz`,
`hi@gotimeless.ai` → `--account timeless`). A private window avoids picking up
your own Google session.

```bash
cd /home/ssm-user/choiz-mcp-gateway
sudo docker compose run --rm -it --no-deps -v "$PWD:/work" \
    --entrypoint python gmail_timeless_mcp /opt/reauth.py --account timeless
```

1. It prints a Google URL. Open it signed in as the shared mailbox, tick every
   permission ("read" and "manage drafts"), approve.
2. The browser lands on `http://localhost:8765/?...` and says it cannot connect.
   Expected. Copy the whole address and paste it at the prompt.
3. The script refuses to write anything if you signed in as someone else or a
   permission was unticked. On success it backs up `.env` to
   `.env.bak-<timestamp>` (holds the OLD token), replaces
   `GMAIL_<KEY>_REFRESH_TOKEN`, and sets `GMAIL_<KEY>_ALLOW_DRAFTS=true`.
4. Apply: `sudo docker compose up -d gmail_timeless_mcp`, then
   `sudo docker compose logs --tail 20 gmail_timeless_mcp` should show
   `drafts=on` and the account's scopes including `gmail.compose`.

Repeat with `gmail_choiz_mcp ... --account choiz`.

**Rollback, from lightest to heaviest:**

- Drafts off, keep the token: set `GMAIL_<KEY>_ALLOW_DRAFTS=false` in `.env`,
  `sudo docker compose up -d gmail_<key>_mcp`. The draft tools disappear;
  reads and attachments keep working.
- Back to the previous token: `sudo cp .env.bak-<timestamp> .env` and
  `up -d` (the old read-only token stays valid; minting a new one does not
  revoke it).
- Read-only token for good: run the same command with `--readonly`.
- Code: revert the commit on master; CI rebuilds `gmail:latest` from the old
  code and redeploys. (`IMAGE_TAG` in `.env` is global to every service in
  compose.yml, so pinning it to an old sha only works if every image was built
  at that sha — prefer the revert.)

To revoke the MCP's access to a mailbox entirely: signed in as that mailbox,
myaccount.google.com → Security → Third-party apps → remove the app.

## Revoking a user

Remove them from Google Workspace (or from the `choiz.com.mx` group that can sign in). The next time they try to auth, Google rejects them; the Worker never mints a token for a non-`@choiz.com.mx` email. Their existing bearer token keeps working until it expires or is manually purged from KV.

To nuke a specific active token immediately: identify it in the Cloudflare KV dashboard (`OAUTH_KV` namespace, key prefix `token:` or similar depending on the OAuth provider library's schema) and delete it.

## Troubleshooting playbook

| Symptom | Likely cause | Where to look |
|---|---|---|
| Claude.ai says "Authorization failed" right after Google login | Redirect URI in Google does not exactly match `https://mcp.choiz.com.mx/callback`, OR user is not in `@choiz.com.mx`, OR OAuth consent screen is `External` + user not a test user | `wrangler tail` shows the `/callback` status; Google Cloud Console shows audience type |
| Claude.ai connects but every tool call fails with 401 | `WORKER_SHARED_SECRET` drift between Worker and EC2 `.env` | Compare `wrangler secret list` with `grep ^WORKER_SHARED_SECRET ~/choiz-mcp-gateway/.env` |
| Claude.ai connects but tool call returns 502 | MCP container crashed or is unreachable from the gateway | `docker compose ps`, `docker compose logs <name>_mcp --tail=100` |
| `https://mcp.choiz.com.mx/` returns Cloudflare 1033 or similar | Tunnel is down | `sudo systemctl status cloudflared` |
| MCP container keeps restarting | Usually bad credentials in env, or missing `--streamableHttpPath /` in supergateway command | `docker compose logs <name>_mcp` |
| "upstream_unavailable" from gateway | MCP container is up but not listening on 8080, or gateway's `UPSTREAM_*` env var is wrong | Exec into gateway container and `curl http://<name>_mcp:8080` |
| Deploy fails at the SSM step with empty output / `Undeliverable`; Fleet Manager says "Connection lost"; a reboot does not fix it | SSM agent (a snap) cannot start because snapd is masked or stopped | [SSM agent offline](#ssm-agent-offline-deploys-fail-with-undeliverable) below |

## SSM agent offline (deploys fail with Undeliverable)

**What it looks like.** `deploy-gateway.yml` fails at the SSM step with empty
output; in the console the command is `Undeliverable`, Fleet Manager shows the
instance as "Connection lost", and rebooting changes nothing. The MCPs keep
serving traffic (the tunnel does not depend on SSM) — only admin and deploys
are cut off.

**Why (incident 2026-11-17 → 2026-12-02).** On this Ubuntu 24.04 AMI the SSM
agent is the `amazon-ssm-agent` **snap** (unit
`snap.amazon-ssm-agent.amazon-ssm-agent`), so it cannot start without snapd.
`snapd.service` had been masked and disabled on the host (2026-04-27, origin
unknown). That is harmless while the agent keeps running, but whenever snapd's
"system key" changes (snapd itself upgraded — it went 2.73 → 2.76 on
2026-07-22 — or a kernel/AppArmor change) `snap run` waits for snapd to
regenerate the security profiles before starting the app. With snapd masked
that never happens, so the first time the agent stopped (2026-11-17) it never
came back: its journal repeats `error: timeout waiting for snap system profiles
to get updated` and the restart counter climbs every ~12 s.

**Getting a shell without SSM (break-glass).** There is no key pair and no
inbound rule by design. Use EC2 Instance Connect over the VPN, and close it
right after:

```sh
# 1. Temporary inbound rule: tcp/22 from the VPN server's PRIVATE IP only (/32).
#    The VPN NATs its clients, so that is the source address the EC2 sees.
aws ec2 authorize-security-group-ingress --group-id <gateway-sg> \
  --ip-permissions 'IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=<vpn-server-ip>/32,Description="TEMP break-glass - remove after"}]'
# 2. Push a throw-away key (valid 60 s) and connect while on the VPN.
ssh-keygen -t ed25519 -N "" -f ./eic
aws ec2-instance-connect send-ssh-public-key --instance-id <instance-id> \
  --instance-os-user ubuntu --ssh-public-key file://eic.pub
ssh -i ./eic ubuntu@<instance-private-ip>
# 3. As soon as SSM is back: remove the rule and the key.
aws ec2 revoke-security-group-ingress --group-id <gateway-sg> --security-group-rule-ids <sgr-id>
rm -f ./eic ./eic.pub
```

**Diagnose** (wrap `snap` commands in `timeout`: they hang or fail while snapd is down):

```sh
systemctl status snap.amazon-ssm-agent.amazon-ssm-agent --no-pager
journalctl -u snap.amazon-ssm-agent.amazon-ssm-agent -n 20 --no-pager
systemctl show snapd.service -p LoadState     # "masked" = this incident
```

**Fix:**

```sh
sudo systemctl unmask snapd.service
sudo systemctl enable --now snapd.socket snapd.service
sudo snap wait system seed.loaded
sudo snap refresh --hold        # see "Snap refreshes" below
sudo systemctl restart snap.amazon-ssm-agent.amazon-ssm-agent
```

Then check that Fleet Manager shows the instance **Online** (or
`aws ssm describe-instance-information --filters Key=InstanceIds,Values=<instance-id>
--query 'InstanceInformationList[0].PingStatus'`), and re-run the failed deploy
job (`gh run rerun <run-id> --failed`).

**Rules for this host:**

- Never mask or disable snapd: SSM dies at the next agent restart after any
  snapd, kernel or AppArmor update (unattended-upgrades is on).
- Snap auto-refresh is **held indefinitely** (`snap refresh --time` shows
  `hold: forever`). That keeps the old behaviour (no automatic snap updates,
  which restart the agent and can cut a deploy in flight). Holds only stop
  *automatic* refreshes: update by hand in a quiet window with
  `sudo snap refresh`, or undo with `sudo snap refresh --unhold`. When snapd
  first came back on 2026-12-02 it refreshed the agent once
  (3.3.4121.0 → 3.3.4793.0) before the hold took effect.
- `host-snapshot` logs both `ssm_agent` (the snap unit) and `snapd` every
  minute — check `/var/log/host-snapshot/` when SSM misbehaves. (Versions
  installed before 2026-12-02 checked the deb unit and always logged
  `inactive`; re-install per `host/host-snapshot/README.md`.)

## Backups

There is intentionally no state worth backing up on the EC2.

- The repo is the source of truth; it lives in GitHub.
- Secrets live on the EC2 `.env` + in Wrangler secrets. Store the master copies in a password manager.
- Cloudflare KV (tokens + DCR registrations) rebuilds itself: users re-auth after a wipe and connectors re-register.
- If the EC2 is destroyed, the recovery path is: launch a new EC2 (ARM64 / Graviton) with the same IAM role + SSM agent, copy `compose.yml` from the repo and restore `.env`, `sudo docker login ghcr.io` as root, `sudo docker compose pull && up -d`, then re-run the cloudflared setup (login + create + config + systemd install). Update `EC2_INSTANCE_ID` in GitHub repo secrets so CI/CD targets the new instance.

## Cost

At the time of writing, the stack runs entirely on free or near-free tiers:

- EC2 t4g.small: ~USD 13/mo.
- Cloudflare Workers: free tier (100k requests/day).
- Cloudflare Tunnel: free.
- Cloudflare KV: free tier (1000 writes/day).
- Google OAuth: free.
- RDS: already paid for by the data team.

Total marginal cost of this project: the EC2 bill.
