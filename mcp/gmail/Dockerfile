# Gmail MCP — custom server, no upstream package to wrap.
#
# Shared inboxes (hola@choiz.com.mx, hi@gotimeless.ai) over the Gmail REST API,
# ONE CONTAINER PER MAILBOX (gmail_choiz_mcp / gmail_timeless_mcp, slugs
# /mcp/gmail-choiz and /mcp/gmail-timeless), one credential each.
#
# Auth: one OAuth refresh token PER MAILBOX, not a service account with
# domain-wide delegation. DWD would make this container able to read every
# mailbox in both domains; a per-mailbox token reaches exactly one. See the
# module docstring in entrypoint.py and mint_token.py for how to obtain them.
#
# Surface (2026-12-02): reads + attachment CONTENTS (text extraction; images
# and scanned PDFs as small JPEGs) are always on and need only gmail.readonly.
# DRAFTS (create/update/delete) need gmail.compose AND the GMAIL_ALLOW_DRAFTS
# kill-switch (dhl/sheets pattern; off = the tools are removed at import).
# gmail.compose would also allow sending, so "never send" is enforced in code:
# there is no send tool, and the build below FAILS if a send call ever appears
# in entrypoint.py.
#
# Shape mirrors dhl / powerbi / viral-loops: MCPServer + REST client,
# stateless_http=True, served in-process over Streamable HTTP. No supergateway
# (dropped stack-wide 2026-05-07).

FROM python:3.12-slim

# ca-certificates: HTTPS to gmail.googleapis.com + oauth2.googleapis.com.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Pin mcp to 1.25.0 to match the rest of the stack (warehouse / facebook /
# instagram / ga4 / powerbi / tiktok-organic / dhl / viral-loops).
# google-api-python-client ships the bundled gmail v1 discovery document, which
# is what lets entrypoint.py build the client with static_discovery=True (no
# network round-trip, no discovery cache on disk).
# mcp 2.x is REQUIRED: protocol revision 2026-07-28 removed the initialize
# handshake and added the mandatory server/discover RPC. Every 1.x release tops
# out at 2025-11-25 and answers the new revision with a bare HTTP 400, which the
# client reports as "Connection closed" on every tool call. 2.x renamed FastMCP
# to MCPServer -- see entrypoint.py. Pinned EXACTLY.
# pypdfium2 (PDF text + page rendering) and pillow (image downscaling) ship
# manylinux aarch64 wheels, so the Graviton build needs no compiler and no apt
# packages. pillow-heif adds iPhone HEIC photos. Bounded, not pinned: a major
# bump should be a deliberate change, not a side effect of a rebuild.
RUN pip install --no-cache-dir \
    'mcp==2.2.0' \
    'google-api-python-client>=2.140,<3' \
    'google-auth>=2.30,<3' \
    'pypdfium2>=4.30,<6' \
    'pillow>=11,<14' \
    'pillow-heif>=0.18,<2'

# Flush stdout immediately so init logs land in `docker logs` without delay.
ENV PYTHONUNBUFFERED=1

COPY entrypoint.py /opt/entrypoint.py
# Operator-only re-consent script (stdlib). Never imported by the server; run
# by hand with `docker compose run ... /opt/reauth.py` (docs/OPERATIONS.md).
COPY reauth.py /opt/reauth.py

# NEVER SEND. Fails the build if entrypoint.py ever calls a Gmail send method
# (messages.send / drafts.send) or imports one. gmail.compose would allow it at
# the API level, so this check is part of the security boundary, not lint.
RUN python -c "import re, sys; src = open('/opt/entrypoint.py', encoding='utf-8').read(); hits = re.findall(r'[.]send[ ]*[(]|send_message|[.]import_[ ]*[(]|[.]insert[ ]*[(]', src); sys.exit('entrypoint.py must never send mail; found: %s' % hits) if hits else print('no-send check OK')"

# Fail the BUILD, not production, if the SDK layout moves again. Asserts the
# protocol revision and the exact transport kwargs run() forwards, plus a
# syntax check of the entrypoint.
RUN python -c "import inspect, py_compile, sys; from mcp.server.mcpserver import MCPServer; from mcp_types.version import KNOWN_PROTOCOL_VERSIONS as K; assert '2026-07-28' in K, K; p = inspect.signature(MCPServer.run_streamable_http_async).parameters; missing = [k for k in ('host','port','streamable_http_path','stateless_http') if k not in p]; sys.exit('run_streamable_http_async lost kwargs: %s' % missing) if missing else None; py_compile.compile('/opt/entrypoint.py', doraise=True); import pypdfium2, PIL, pillow_heif; print('import check OK, protocols:', K)"


EXPOSE 8080

ENTRYPOINT ["python", "/opt/entrypoint.py"]
