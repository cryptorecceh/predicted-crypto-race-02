#!/usr/bin/env python3
"""Steady Tide Macro — live paper-trading bot for predicted-crypto-race-02.

Strategy in one paragraph: buy small dips, only in calm uptrends, and leave
quickly. For BTC/ETH/SOL we track an hourly EMA(34) "tide line" and a slower
EMA(96) regime line from Coinbase public candles. When the live price sags
below the tide line while the regime is still rising and 24h realized
volatility is calm, we buy one $450 tranche; a deeper sag adds a second.
Positions exit when price reverts to the tide line, on a hard -1.1% stop, or
after 14 hours. Gross exposure is capped near 2.7% of the $100k paper
equity, because the race scores MPPM(gamma=10): variance is punished far
harder than small steady gains are rewarded.

Parameters below were frozen before the live run from a 6-window disjoint
walk-forward on Coinbase hourly data (see README) and are not retuned after
losses. Hard rails: daily kill switch at -0.25% equity, flatten before the
deadline, every order tagged mf1.<commit8>.<n> with a persisted counter,
every decision logged as JSON lines. Paper money only; the API key is read
from the environment or a private file outside this repository.
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# --- frozen parameters (walk-forward 2026-12-22, do not retune live) ---
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
EMA_FAST = 34            # tide line, hourly bars
EMA_SLOW = 96            # regime line, hourly bars
ENTRY_DEV = -0.0045      # first tranche: price 0.45% under the tide line
ADD_DEV = -0.0090        # second tranche: 0.90% under
EXIT_DEV = -0.0015       # leave once price reverts to within 0.15%
STOP_RET = -0.011        # hard stop per position
MAX_HOLD_H = 14.0
VOL_GATE = 0.009         # max stdev of last 24 hourly log returns
FREEFALL = 0.03          # never catch a knife >3% under the regime line
TRANCHE_USD = 450.0
MAX_TRANCHES = 2         # per symbol
KILL_SWITCH = -0.0025    # daily equity drawdown that flattens + halts
POLL_SEC = 300
FLATTEN_AT = "2026-12-22T20:45:00Z"   # 30 min before the race deadline
DEADLINE = "2026-12-22T21:15:00Z"
# Pre-committed fill-shortfall schedule: if the tape shows fewer than 10
# fills late in the race, dip thresholds scale down by these factors at
# these times, and at the last step the trend gate also opens (half-size
# tranches, same stop) so a one-way downtrend cannot starve the fill
# minimum. Written down before launch so it is a rule, not a panic.
SHORTFALL = [("2026-12-22T14:15:00Z", 0.6, False),
             ("2026-12-22T17:15:00Z", 0.35, True)]

STATE_PATH = Path(os.environ.get(
    "BOT_STATE", str(Path.home() / ".steady-tide-state.json")))
LOG_PATH = os.environ.get("BOT_LOG", "")
STOP_PATH = Path(os.environ.get(
    "BOT_STOP_FILE", str(Path.home() / ".steady-tide-STOP")))


def utcnow():
    return datetime.now(timezone.utc)


def parse_ts(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def log(event, **fields):
    row = {"ts": utcnow().isoformat(), "event": event, **fields}
    line = json.dumps(row, default=str)
    print(line, flush=True)
    if LOG_PATH:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def http_json(url, method="GET", payload=None, headers=None, timeout=45):
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "steady-tide/1.0"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY"))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"https": proxy, "http": proxy})
        if proxy else urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class Predicted:
    """Thin client for the predicted.gg paper-trading API."""

    def __init__(self, base_url, api_key):
        self.base = base_url.rstrip("/")
        self.key = api_key

    def call(self, method, path, payload=None):
        last = None
        for attempt in range(4):
            try:
                return http_json(self.base + path, method, payload,
                                 {"Authorization": f"Bearer {self.key}"})
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"HTTP {exc.code} {path}: {body}") from exc
            except Exception as exc:  # socket reset, timeout: back off, retry
                last = exc
                time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"{method} {path} failed after retries: {last}")

    def account(self):
        return self.call("GET", "/v1/account")

    def positions(self):
        doc = self.call("GET", "/v1/positions")
        out = {}
        for item in doc.get("items", []):
            out[item["symbol"]] = {
                "qty": float(item.get("qty") or 0.0),
                "mark": float(item["mark_price"]) if item.get("mark_price") else None,
            }
        return out

    def order(self, payload):
        return self.call("POST", "/v1/orders", payload)


def coinbase_hourly(symbol):
    """Hourly closes (oldest first) from Coinbase's public candle endpoint."""
    url = (f"https://api.exchange.coinbase.com/products/{symbol}"
           f"/candles?granularity=3600")
    rows = http_json(url)
    rows.sort(key=lambda c: c[0])
    return [float(c[4]) for c in rows]


def coinbase_spot(symbol):
    doc = http_json(
        f"https://api.exchange.coinbase.com/products/{symbol}/ticker")
    return float(doc["price"])


def ema_last(values, span):
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def realized_vol(closes, bars=24):
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - bars, len(closes))]
    mean = sum(rets) / len(rets)
    return math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))


class TideBot:
    def __init__(self, api, commit8):
        self.api = api
        self.commit8 = commit8
        self.state = self._load_state()

    def _load_state(self):
        if STATE_PATH.is_file():
            try:
                return json.loads(STATE_PATH.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        return {"seq": 0, "fills": 0, "entries": {}, "day": None,
                "day_start_equity": None, "halted_day": None}

    def _save_state(self):
        STATE_PATH.write_text(json.dumps(self.state, indent=2),
                              encoding="utf-8")

    def _next_tag(self):
        self.state["seq"] += 1
        self._save_state()
        return f"mf1.{self.commit8}.{self.state['seq']}"

    def place(self, symbol, side, notional=None, qty=None, reason=""):
        payload = {
            "client_order_id": self._next_tag(),
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
        }
        if notional is not None:
            payload["notional"] = f"{notional:.2f}"
        if qty is not None:
            payload["qty"] = f"{qty:.8f}"
        try:
            accepted = self.api.order(payload)
        except RuntimeError as exc:
            log("order_rejected", symbol=symbol, side=side, reason=reason,
                tag=payload["client_order_id"], error=str(exc))
            return None
        order = accepted.get("order", {})
        receipt = accepted.get("receipt", {})
        self.state["fills"] += 1
        self._save_state()
        log("order_accepted", symbol=symbol, side=side, reason=reason,
            tag=payload["client_order_id"], status=order.get("status"),
            order_id=receipt.get("order_id"),
            notional=payload.get("notional"), qty=payload.get("qty"))
        return accepted

    def flatten(self, positions, reason):
        for symbol, pos in positions.items():
            if pos["qty"] > 0:
                self.place(symbol, "sell", qty=pos["qty"], reason=reason)
                self.state["entries"].pop(symbol, None)
        self._save_state()

    def entry_scale(self):
        """(dev scale, trend gate open?) from the shortfall schedule."""
        scale, open_gate = 1.0, False
        if self.state["fills"] < 10:
            for when, factor, opens in SHORTFALL:
                if utcnow() >= parse_ts(when):
                    scale, open_gate = factor, opens
        return scale, open_gate

    def cycle(self):
        account = self.api.account()
        equity = float(account["equity"])
        today = utcnow().strftime("%Y-%m-%d")
        if self.state["day"] != today:
            self.state["day"] = today
            self.state["day_start_equity"] = equity
            self._save_state()
        positions = self.api.positions()
        log("cycle", equity=equity, cash=account.get("cash"),
            fills=self.state["fills"],
            positions={s: p["qty"] for s, p in positions.items() if p["qty"]})

        if STOP_PATH.exists() or utcnow() >= parse_ts(FLATTEN_AT):
            self.flatten(positions, "flatten_deadline_or_stop")
            return False
        day_start = self.state["day_start_equity"] or equity
        if equity < day_start * (1.0 + KILL_SWITCH):
            if self.state["halted_day"] != today:
                log("kill_switch", equity=equity, day_start=day_start)
                self.flatten(positions, "kill_switch")
                self.state["halted_day"] = today
                self._save_state()
            return True
        if self.state["halted_day"] == today:
            return True

        scale, open_gate = self.entry_scale()
        for symbol in SYMBOLS:
            try:
                self._symbol_step(symbol, positions.get(symbol),
                                  scale, open_gate)
            except Exception as exc:
                log("symbol_error", symbol=symbol, error=str(exc))
        return True

    def _symbol_step(self, symbol, pos, scale, open_gate=False):
        closes = coinbase_hourly(symbol)
        if len(closes) < EMA_SLOW + 30:
            log("skip_short_history", symbol=symbol, bars=len(closes))
            return
        spot = coinbase_spot(symbol)
        tide = ema_last(closes, EMA_FAST)
        regime = ema_last(closes, EMA_SLOW)
        dev = (spot - tide) / tide
        vol = realized_vol(closes)
        held = pos["qty"] if pos else 0.0
        entry = self.state["entries"].get(symbol)
        log("signal", symbol=symbol, spot=spot, dev=round(dev, 5),
            vol=round(vol, 5), uptrend=tide > regime, held=held)

        if held > 0 and entry:
            ret = spot / entry["avg_price"] - 1.0
            age_h = (utcnow().timestamp() - entry["first_ts"]) / 3600.0
            if dev > EXIT_DEV or ret < STOP_RET or age_h > MAX_HOLD_H:
                why = ("reverted" if dev > EXIT_DEV else
                       "stop" if ret < STOP_RET else "max_hold")
                if self.place(symbol, "sell", qty=held, reason=why):
                    self.state["entries"].pop(symbol, None)
                    self._save_state()
                return
            # deeper tranches only into a deeper sag, never averaging a
            # stop; the shortfall step allows a third tranche
            cap = MAX_TRANCHES + 1 if open_gate else MAX_TRANCHES
            add_at = ADD_DEV * scale * entry["tranches"]
            if (entry["tranches"] < cap
                    and dev < add_at and ret > STOP_RET / 2):
                if self.place(symbol, "buy", notional=TRANCHE_USD,
                              reason="add_tranche"):
                    n = entry["tranches"]
                    entry["avg_price"] = (
                        entry["avg_price"] * n + spot) / (n + 1)
                    entry["tranches"] = n + 1
                    self._save_state()
            return

        if held > 0 and not entry:
            # Position we did not record (restart gap): adopt it so the
            # exit rules still guard it.
            self.state["entries"][symbol] = {
                "avg_price": spot, "tranches": 1,
                "first_ts": utcnow().timestamp()}
            self._save_state()
            return

        calm = (vol < VOL_GATE and spot > regime * (1.0 - FREEFALL))
        trend_ok = tide > regime or open_gate
        if calm and trend_ok and dev < ENTRY_DEV * scale:
            size = TRANCHE_USD if tide > regime else TRANCHE_USD / 2.0
            if self.place(symbol, "buy", notional=size,
                          reason="dip_entry" if tide > regime
                          else "dip_entry_shortfall"):
                self.state["entries"][symbol] = {
                    "avg_price": spot, "tranches": 1,
                    "first_ts": utcnow().timestamp()}
                self._save_state()


def load_credentials():
    key = os.environ.get("CT_API_KEY", "").strip()
    base = (os.environ.get("PREDICTED_API_URL")
            or os.environ.get("CT_API_URL")
            or "https://api.predicted.gg")
    private = os.environ.get("PREDICTED_PRIVATE_FILE", "").strip()
    if private and Path(private).is_file():
        doc = json.loads(Path(private).read_text(encoding="utf-8"))
        key = key or doc.get("api_key", "")
        base = doc.get("base_url", base)
    if not key:
        raise SystemExit("CT_API_KEY or PREDICTED_PRIVATE_FILE is required")
    return base, key


def main():
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if len(commit8) != 8 or any(c not in "0123456789abcdef"
                                for c in commit8):
        raise SystemExit("RACE_COMMIT8 must be 8 hex chars of the commit SHA")
    base, key = load_credentials()
    bot = TideBot(Predicted(base, key), commit8)
    log("bot_start", base=base, commit8=commit8, symbols=SYMBOLS,
        tranche_usd=TRANCHE_USD, flatten_at=FLATTEN_AT)
    while utcnow() < parse_ts(DEADLINE):
        try:
            if not bot.cycle():
                break
        except Exception as exc:
            log("cycle_error", error=str(exc))
        time.sleep(POLL_SEC)
    log("bot_stop", fills=bot.state["fills"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
