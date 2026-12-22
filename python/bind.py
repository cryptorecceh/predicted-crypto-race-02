#!/usr/bin/env python3
"""Bind-by-receipt for Steady Tide Macro (predicted-crypto-race-02).

Places one resting BTC-USD limit order far below the touch (qty 0.0001 at
$1, good-til-cancelled) whose client_order_id is the deterministic make.fun
bind nonce, then writes {handle, order, receipt} to ../PREDICTED.json. The
order is designed never to fill; it exists so the grader can tie this repo
to the fresh predicted.gg agent that trades the race.

Environment (never commit the key):
  CT_API_KEY              predicted.gg agent API key
  MAKEFUN_ACCOUNT_ID      make.fun account id
  PREDICTED_AGENT_ID      predicted.gg agent id (agt_...)
  PREDICTED_AGENT_HANDLE  predicted.gg agent handle
  PREDICTED_API_URL       optional, default https://api.predicted.gg
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

SLUG = "predicted-crypto-race-02"


def bind_nonce(account_id, agent_id):
    preimage = (f"makefun predicted bind v1\n{SLUG}\n"
                f"{account_id}\n{agent_id}").encode("utf-8")
    digest = hashlib.sha256(preimage).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "mf1:" + encoded[:40]


def post_order(base, key, payload):
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY"))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"https": proxy, "http": proxy})
        if proxy else urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        base.rstrip("/") + "/v1/orders",
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "User-Agent": "steady-tide/1.0"})
    with opener.open(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    missing = [n for n in ("CT_API_KEY", "MAKEFUN_ACCOUNT_ID",
                           "PREDICTED_AGENT_ID", "PREDICTED_AGENT_HANDLE")
               if not os.environ.get(n)]
    if missing:
        print(f"missing env: {', '.join(missing)}", file=sys.stderr)
        return 1
    base = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    nonce = bind_nonce(os.environ["MAKEFUN_ACCOUNT_ID"],
                       os.environ["PREDICTED_AGENT_ID"])
    accepted = post_order(base, os.environ["CT_API_KEY"], {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    })
    if "order" not in accepted or "receipt" not in accepted:
        print(f"unexpected response: {sorted(accepted)}", file=sys.stderr)
        return 1
    out = Path(__file__).resolve().parent.parent / "PREDICTED.json"
    out.write_text(json.dumps(
        {"handle": handle, "order": accepted["order"],
         "receipt": accepted["receipt"]}, indent=2) + "\n",
        encoding="utf-8")
    print(f"bind receipt for @{handle} written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
