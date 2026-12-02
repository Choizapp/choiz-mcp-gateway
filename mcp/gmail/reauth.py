#!/usr/bin/env python3
"""Re-authorize ONE shared mailbox in place on the EC2 — no secret leaves the box.

mint_token.py needs the OAuth client secret on a laptop and prints the new
refresh token there, so both have to be copied by hand between the laptop and
the EC2 .env. This script avoids that: it runs inside the gmail image ON the
EC2, reads the client id/secret from the .env, and writes the new token back
into the .env itself. The only thing that crosses machines is Google's one-time
authorization code, which is useless without the client secret.

From a Session Manager shell on the gateway EC2 (stdlib only, no installs):

    cd <EC2_REPO_PATH>      # the folder holding compose.yml + .env
    sudo docker compose run --rm -it --no-deps -v "$PWD:/work" \
        --entrypoint python gmail_timeless_mcp /opt/reauth.py --account timeless

1. It prints a Google URL. Open it in a browser signed in AS THE SHARED MAILBOX
   (hi@gotimeless.ai / hola@choiz.com.mx), not as yourself, and approve.
2. The browser then lands on http://localhost:8765/?...code=... and shows
   "can't be reached". That is expected: copy that whole address and paste it
   at the prompt.
3. The script exchanges the code, refuses to write anything unless the token
   belongs to GMAIL_<KEY>_EMAIL and carries the requested scopes, backs up the
   .env to .env.bak-<timestamp>, replaces GMAIL_<KEY>_REFRESH_TOKEN, and sets
   GMAIL_<KEY>_ALLOW_DRAFTS (true, or false with --readonly). It never prints
   the token.
4. Apply it:  sudo docker compose up -d gmail_<key>_mcp

--readonly mints a read-only token and turns drafts off: the rollback path.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
PROFILE_URI = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
# Loopback redirect, allowed for "Desktop app" OAuth clients on any port.
# Nothing listens there on purpose: the browser shows an error page whose
# address bar carries the code, and the operator pastes it back here.
REDIRECT_URI = "http://localhost:8765/"
READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"


def parse_env(path: str) -> tuple[list[str], dict[str, str]]:
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    values: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        if match:
            value = match.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            values.setdefault(match.group(1), value)
    return lines, values


def set_line(lines: list[str], name: str, value: str, must_exist: bool) -> list[str]:
    pattern = re.compile(rf"^\s*{re.escape(name)}\s*=")
    out, found = [], False
    for line in lines:
        if pattern.match(line):
            if not found:
                out.append(f"{name}={value}")
            found = True  # drop duplicates: compose would read the first anyway
        else:
            out.append(line)
    if not found:
        if must_exist:
            raise SystemExit(f"{name} is not in the .env; refusing to guess where it goes.")
        out.append(f"{name}={value}")
    return out


def post_form(url: str, data: dict[str, str]) -> dict:
    body = urllib.parse.urlencode(data).encode()
    request = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise SystemExit(f"Google rejected the code exchange ({exc.code}): {detail}") from None


def get_json(url: str, access_token: str) -> dict:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(request, timeout=20) as resp:
        return json.load(resp)


def extract_code(pasted: str, state: str) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(pasted.strip()).query)
    if "error" in query:
        raise SystemExit(f"Google returned an error: {query['error'][0]}. Nothing was changed.")
    if query.get("state", [""])[0] != state:
        raise SystemExit("That address does not belong to this run (state mismatch). Nothing was changed.")
    code = query.get("code", [""])[0]
    if not code:
        raise SystemExit("No ?code= in that address. Paste the whole URL from the address bar.")
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--account", required=True, help="choiz or timeless")
    parser.add_argument("--env-file", default="/work/.env")
    parser.add_argument("--readonly", action="store_true", help="read-only token, drafts off")
    args = parser.parse_args()

    key = args.account.strip().upper()
    lines, env = parse_env(args.env_file)
    email = env.get(f"GMAIL_{key}_EMAIL", "")
    client_id = env.get(f"GMAIL_{key}_CLIENT_ID", "")
    client_secret = env.get(f"GMAIL_{key}_CLIENT_SECRET", "")
    if not (email and client_id and client_secret):
        raise SystemExit(f"GMAIL_{key}_EMAIL / _CLIENT_ID / _CLIENT_SECRET must be set in {args.env_file}.")
    if f"GMAIL_{key}_REFRESH_TOKEN" not in env:
        raise SystemExit(f"GMAIL_{key}_REFRESH_TOKEN is not in {args.env_file}; refusing to guess where it goes.")

    scopes = [READONLY_SCOPE] if args.readonly else [READONLY_SCOPE, COMPOSE_SCOPE]
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = AUTH_URI + "?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            "prompt": "consent",
            "login_hint": email,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    print(f"\n1) Open this URL in a browser signed in as {email} (NOT your own account):\n")
    print(url)
    print("\n2) Approve. The browser will fail to open localhost:8765 — that is expected.")
    pasted = input("3) Paste the full address from the browser bar here: ")
    code = extract_code(pasted, state)

    token = post_form(
        TOKEN_URI,
        {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
    )
    refresh_token = token.get("refresh_token")
    if not refresh_token:
        raise SystemExit("Google returned no refresh_token. Revoke the app for that mailbox and retry.")
    granted = set((token.get("scope") or "").split())
    missing = [s for s in scopes if s not in granted]
    if missing:
        raise SystemExit(
            "The approval did not include: " + ", ".join(m.rsplit("/", 1)[-1] for m in missing)
            + ". Tick every permission on the consent screen and retry. Nothing was changed."
        )
    actual = (get_json(PROFILE_URI, token["access_token"]).get("emailAddress") or "").lower()
    if actual != email.lower():
        raise SystemExit(
            f"You signed in as {actual}, but GMAIL_{key}_EMAIL is {email}. Nothing was changed. "
            "Sign out of Google in that browser (or use a private window) and retry."
        )

    lines = set_line(lines, f"GMAIL_{key}_REFRESH_TOKEN", refresh_token, must_exist=True)
    lines = set_line(lines, f"GMAIL_{key}_ALLOW_DRAFTS", "false" if args.readonly else "true", must_exist=False)
    backup = f"{args.env_file}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(args.env_file, backup)
    os.chmod(backup, 0o600)
    # Rewrite in place (not rename): keeps owner/permissions and works through a bind mount.
    with open(args.env_file, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    print(f"\nOK: new token for {actual} saved; scopes = {sorted(s.rsplit('/', 1)[-1] for s in granted)}.")
    print(f"GMAIL_{key}_ALLOW_DRAFTS={'false' if args.readonly else 'true'}. Backup: {backup} (holds the old token).")
    print(f"Apply it now:  sudo docker compose up -d gmail_{args.account.strip().lower()}_mcp")
    return 0


if __name__ == "__main__":
    sys.exit(main())
