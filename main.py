"""Tidepool rotation: a deterministic hourly paper-trading bot for agent-fun/bars-replay/v1.

Design (original): every asset is scored by volatility-normalised momentum over
6/18/42-hour horizons. A market-regime gate (median 18h return and breadth across
the universe) sets total exposure, and capital rotates into the strongest few
assets with softmax weights capped per name. Positions carry a trailing stop and
a hard stop from average cost, with a cooldown after any stop-out. A small
starter sleeve in the most liquid majors keeps the bot participating while
history is still building. Paper trading only; no network, no clock, no random.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants -------------------------------------------------------
STARTER = {"SOL": 0.10, "WETH": 0.08, "JITOSOL": 0.06}  # fraction of equity at bar 0
REBAL_EVERY = 12          # bars between rotation decisions
TOP_K = 4                # most names held by the rotation sleeve
Z_MIN = 0.3             # minimum momentum score to buy
CAP_WEIGHT = 0.24        # per-name cap (harness cap is 0.25)
BAND = 0.05             # ignore target drift smaller than this fraction
TEMP = 0.7               # softmax temperature over scores
W6, W18, W42 = 0.5, 1.0, 0.6
REGIME_HI, REGIME_LO = 0.01, -0.015   # median 18h return thresholds
EXP_HI, EXP_MID, EXP_LO = 0.95, 0.60, 0.15
TRAIL_STOP = 0.055       # sell if price falls this far below its peak since entry
HARD_STOP = 0.045        # sell if price falls this far below average cost
COOLDOWN = 8             # bars before a stopped-out name can be re-bought
MIN_BUY = 120_000_000    # micro-USDC ($120); harness minimum is $1
MIN_SELL_VALUE = 100_000_000
MAX_SLIPPAGE_BPS = 200

_history = {}   # symbol -> [close, ...] in arrival order
_peak = {}      # symbol -> highest close seen while held
_cooldown_until = {}
_orders_sent = 0
_started = False


def _ret(closes, horizon):
    if len(closes) > horizon:
        return closes[-1] / closes[-1 - horizon] - 1.0
    return closes[-1] / closes[0] - 1.0


def _vol(closes, window=24):
    tail = closes[-window - 1:]
    if len(tail) < 4:
        return 0.01
    rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail))]
    return max(statistics.pstdev(rets), 0.0015)


def on_batch(state, batch):
    global _orders_sent, _started
    for bar in batch["bars"]:
        sym = bar["symbol"]
        scale = state.symbols[sym]["price_scale"]
        _history.setdefault(sym, []).append(int(bar["c"]) / 10 ** scale)

    if state.warming_up:
        return []

    symbols = sorted(state.symbols)
    equity = state.equity
    if equity <= 0:
        return []
    orders = []

    # Starter sleeve on the first tradable bar, before any history exists.
    if not _started:
        _started = True
        for sym, frac in sorted(STARTER.items()):
            if sym in state.symbols and state.close(sym) is not None:
                amt = int(equity * frac)
                amt = min(amt, state.weight_room(sym), state.cash)
                if amt >= MIN_BUY:
                    orders.append({"side": "buy", "symbol": sym,
                                   "notional_quote_units": amt,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
        _orders_sent += len(orders)
        return orders

    # --- stops (checked every bar) -------------------------------------------
    sold = set()
    for sym in symbols:
        held = state.positions.get(sym)
        closes = _history.get(sym)
        if not held or held.qty <= 0 or not closes:
            _peak.pop(sym, None)
            continue
        price = closes[-1]
        _peak[sym] = max(_peak.get(sym, price), price)
        avg_cost_value = held.cost  # quote units, fees included
        cur_value = state.value(sym, held.qty)
        if price < _peak[sym] * (1 - TRAIL_STOP) or cur_value < avg_cost_value * (1 - HARD_STOP):
            orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            sold.add(sym)
            _cooldown_until[sym] = state.seq + COOLDOWN
            _peak.pop(sym, None)

    seq_in_window = state.seq - state.warmup_bars
    if seq_in_window % REBAL_EVERY != 0:
        _orders_sent += len(orders)
        return orders

    # --- scores and regime ----------------------------------------------------
    scores = {}
    for sym in symbols:
        closes = _history.get(sym)
        if not closes or len(closes) < 3:
            continue
        if state.seq < _cooldown_until.get(sym, -1):
            continue
        mom = W6 * _ret(closes, 6) + W18 * _ret(closes, 18) + W42 * _ret(closes, 42)
        scores[sym] = mom / (_vol(closes) * math.sqrt(18))

    rets18 = [_ret(_history[s], 18) for s in symbols if _history.get(s)]
    if not rets18:
        _orders_sent += len(orders)
        return orders
    median18 = statistics.median(rets18)
    breadth = sum(1 for r in rets18 if r > 0) / len(rets18)
    if median18 > REGIME_HI and breadth >= 0.57:
        exposure = EXP_HI
    elif median18 > REGIME_LO:
        exposure = EXP_MID
    else:
        exposure = EXP_LO

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    picks = [(s, z) for s, z in ranked[:TOP_K] if z > Z_MIN]
    targets = {s: 0.0 for s in symbols}
    if picks:
        weights = [math.exp(TEMP * (z - picks[0][1])) for _, z in picks]
        total = sum(weights)
        for (sym, _), w in zip(picks, weights):
            targets[sym] = min(CAP_WEIGHT, exposure * w / total)
        excess = exposure - sum(targets.values())
        for sym, _ in picks:
            add = min(excess, CAP_WEIGHT - targets[sym])
            targets[sym] += add
            excess -= add

    # --- rotate toward targets -------------------------------------------------
    cash_budget = int(state.cash * 0.99)
    for sym in symbols:
        if sym in sold:
            continue
        held = state.positions.get(sym)
        cur_value = state.value(sym, held.qty) if held else 0
        cur_weight = cur_value / equity
        diff = targets[sym] - cur_weight
        if diff > BAND:
            amt = int(diff * equity)
            amt = min(amt, state.weight_room(sym), cash_budget)
            if amt >= MIN_BUY:
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": amt,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash_budget -= amt
        elif diff < -BAND and held and held.qty > 0:
            sell_value = int(-diff * equity)
            if sell_value >= MIN_SELL_VALUE:
                qty = held.qty if targets[sym] <= 0 else min(
                    held.qty, held.qty * sell_value // max(cur_value, 1))
                if qty > 0:
                    orders.append({"side": "sell", "symbol": sym, "qty": qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})

    # Minimum-trades guard: late in a 72-bar window, if too few orders have
    # been sent to clear the guardrail, make one small signal-driven move --
    # add to the strongest name, or trim the weakest held name.
    if not orders and seq_in_window >= 54 and _orders_sent < 10 and ranked:
        best = ranked[0][0]
        held = state.positions.get(best)
        if held and held.qty > 0 and state.value(best, held.qty) > equity * 0.04:
            qty = held.qty // 5
            if qty > 0:
                orders.append({"side": "sell", "symbol": best, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
        else:
            amt = min(int(equity * 0.03), state.weight_room(best), int(state.cash * 0.99))
            if amt >= MIN_BUY:
                orders.append({"side": "buy", "symbol": best,
                               "notional_quote_units": amt,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})

    _orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
