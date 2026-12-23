"""Bind-by-receipt helper: place the far-below-touch resting BTC-USD limit
buy carrying the deterministic mf1: nonce and write PREDICTED.json.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE.
The resting order at $1 never fills, so out_of_class_fills stays 0.
"""
import base64
import hashlib
import json
import os
import urllib.request

SLUG = "predicted-stocks-week-01"
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main() -> None:
    key = os.environ["CT_API_KEY"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    nonce = bind_nonce(os.environ["MAKEFUN_ACCOUNT_ID"], os.environ["PREDICTED_AGENT_ID"])
    body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        API + "/v1/orders",
        method="POST",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "lentera-steady-equities/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read())
    payload = {"handle": handle, "order": accepted["order"], "receipt": accepted["receipt"]}
    with open("PREDICTED.json", "w") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    print(f"bound @{handle} nonce={nonce} order={accepted['receipt'].get('order_id')}")


if __name__ == "__main__":
    main()
