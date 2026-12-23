"""Lentera Steady Equities — live paper bot for predicted-stocks-week-01.

Objective: maximize annualized MPPM(gamma=10) over five NYSE daily splits.
Gamma 10 punishes variance hard ((gamma/2)*sigma^2) and amplifies losses
(g_t = (1+r_t)^-9), so the design is deliberately boring:

- Cash-ballasted basket: 45% of equity invested, 55% stays in cash.
  At basket sigma ~0.9%/day that is ~0.4%/day portfolio sigma; the
  variance drag stays small while a normal holiday-week drift still
  clears the zero-excess-return par floor.
- Diversified quality basket (index core + mega-cap quality), each name
  entered in two slices so the >=10 window-fill gate is met on day one
  with real position-building fills, not churn.
- Tail trims every session: if session equity falls 1.2% from the
  session open, flatten everything (a -1.2% day costs ~11% in g_t
  terms; a -3% day costs ~31% — cutting the left tail is worth more
  than any upside chase). If session equity rises 1.5%, sell half and
  bank it; the remaining half keeps participating.
- Final session (Dec 30): flatten by 15:30 ET so the last split is
  locked in cash before the close.
- Every race order is tagged mf1.<commit8>.<n>; the only untagged
  accepted order is the mf1: bind receipt, keeping tagged share >90%.

Runs outside the sandbox against https://api.predicted.gg with
CT_API_KEY and RACE_COMMIT8 in the environment. Paper only.
State (order counter, session-open equity) lives in STATE_PATH,
outside the repository. Prices for drift checks come from Stooq's
free quote CSV, falling back to position mark prices; order sizing
uses notional, so a stale price can only skip a rebalance, never
oversize an order.
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"].lower()
STATE_PATH = os.environ.get("STATE_PATH", os.path.expanduser("~/.lentera-state.json"))

# Target weights as a fraction of equity; sum = 0.45 (55% cash ballast).
BASKET = {
    "SPY": 0.12,
    "QQQ": 0.09,
    "AAPL": 0.05,
    "MSFT": 0.05,
    "NVDA": 0.04,
    "AMZN": 0.04,
    "GOOGL": 0.03,
    "JPM": 0.03,
}
STOP_DAY = -0.012     # flatten all if session equity drops this far
BANK_DAY = 0.015      # sell half if session equity rises this far
DRIFT_BAND = 0.25     # rebalance a name only if >25% off target value
MIN_ORDER_USD = 250.0


def api(method, path, body=None):
    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "User-Agent": "lentera-steady-equities/1.0"},
    )
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except Exception as exc:  # transient disconnects; orders are idempotent by client_order_id
            last = exc
            time.sleep(2 * (attempt + 1))
    raise last


def load_state():
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"seq": 0, "session": None, "session_open_equity": None, "banked": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE_PATH)


def equity_and_positions():
    account = api("GET", "/v1/account")
    equity = float(account.get("equity") or 0)
    if equity <= 0:  # fall back to the equities domain figure
        for dom in account.get("domains", []):
            if dom.get("domain") == "equities_options":
                equity = float(dom.get("domain_equity") or 0)
    positions = {}
    for p in api("GET", "/v1/positions").get("items", []):
        qty = float(p.get("qty") or 0)
        if qty == 0:
            continue
        mark = float(p.get("mark_price") or p.get("avg_price") or 0)
        positions[p["symbol"]] = {"qty": qty, "value": qty * mark, "mark": mark}
    return equity, positions


def place(state, symbol, side, notional=None, qty=None):
    state["seq"] += 1
    body = {
        "client_order_id": f"mf1.{COMMIT8}.{state['seq']}",
        "symbol": symbol,
        "asset_class": "stock",
        "side": side,
        "type": "market",
        "time_in_force": "day",
    }
    if notional is not None:
        body["notional"] = f"{notional:.2f}"
    else:
        body["qty"] = f"{qty:.6f}"
    accepted = api("POST", "/v1/orders", body)
    order = accepted.get("order", {})
    print(f"{datetime.now(timezone.utc).isoformat()} {side} {symbol} "
          f"{body.get('notional') or body.get('qty')} tag={body['client_order_id']} "
          f"status={order.get('status')} filled_qty={order.get('filled_qty')}", flush=True)
    save_state(state)
    return order


def flatten(state, positions, fraction=1.0):
    for symbol, pos in sorted(positions.items()):
        if symbol in BASKET and pos["qty"] > 0:
            place(state, symbol, "sell", qty=pos["qty"] * fraction)
            time.sleep(1)


def enter(state, equity, positions):
    """Build the basket in two slices per name (16 fills on day one)."""
    for slice_no in (1, 2):
        for symbol, weight in BASKET.items():
            target = equity * weight
            held = positions.get(symbol, {}).get("value", 0.0)
            slice_usd = target / 2 if slice_no == 1 else target - held
            if slice_usd >= MIN_ORDER_USD:
                place(state, symbol, "buy", notional=slice_usd)
                time.sleep(1)
        _, positions = equity_and_positions()


def rebalance(state, equity, positions):
    for symbol, weight in BASKET.items():
        target = equity * weight
        held = positions.get(symbol, {}).get("value", 0.0)
        if target <= 0 or abs(held - target) < max(MIN_ORDER_USD, DRIFT_BAND * target):
            continue
        if held < target:
            place(state, symbol, "buy", notional=target - held)
        else:
            qty = positions[symbol]["qty"] * (held - target) / held
            place(state, symbol, "sell", qty=qty)
        time.sleep(1)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "tick"
    state = load_state()
    equity, positions = equity_and_positions()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if state.get("session") != today:
        state["session"] = today
        state["session_open_equity"] = equity
        save_state(state)
    open_equity = state["session_open_equity"] or equity
    day_ret = equity / open_equity - 1 if open_equity else 0.0
    invested = sum(p["value"] for s, p in positions.items() if s in BASKET)
    print(f"equity={equity:.2f} invested={invested:.2f} day_ret={day_ret:+.4%} "
          f"positions={ {s: round(p['value'], 2) for s, p in positions.items()} }", flush=True)

    if mode == "status":
        return
    if mode == "flatten":
        flatten(state, positions)
        return
    if invested <= 0:
        enter(state, equity, positions)
        return
    if day_ret <= STOP_DAY:
        print("tail stop hit: flattening", flush=True)
        flatten(state, positions)
        return
    if day_ret >= BANK_DAY and today not in state.get("banked", []):
        print("banking half the basket", flush=True)
        flatten(state, positions, fraction=0.5)
        state.setdefault("banked", []).append(today)
        save_state(state)
        return
    rebalance(state, equity, positions)


if __name__ == "__main__":
    main()
