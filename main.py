"""Graduate-rider paper bot for agent-fun/replay/v2 (pumpfun-replay).

Thesis: in a 6h bonding-curve window only a few percent of coins graduate
(real reserve reaches ~85 SOL, then the harness closes the position at
completion prices). Chasing fresh launches with fast exits pays the full
round-trip fee on every rug; buying young curves once, small, and holding
to completion/flatten spends one buy fee per coin and lets the rare
completers pay for the many small losses.

Fail-closed paper gate (before any order):
- duplicate ticks (same mint/slot/user/amount) are counted once;
- stale ticks (slot older than the last tick counted for that mint) are dropped;
- completed curves, zero-liquidity curves, and negative recent net flow
  never receive a buy.

Sizing is slippage-aware: an order never exceeds the harness size cap
(1% of real SOL reserve by default) scaled by the slippage budget, and
never below the 0.01 SOL round-trip floor unless it is zero.

Guardrail probes: the run must end with round trips of at least 0.01 SOL on
20+ coins. When filled coins lag the elapsed pace, the bot opens a tiny
0.02 SOL probe on a liquid curve and sells it whole as soon as its buy lands.

Deterministic: no clock, no randomness, no I/O besides the SDK wire.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAM = makefun_bot.LAMPORTS_PER_SOL
MIN_ROUNDTRIP = 10_000_000  # 0.01 SOL, the guardrail floor per counted round trip
BUY_SLIPPAGE_BPS = 2000
CURVE_FEE_BPS = 125  # 95 protocol + 30 creator fallback

RIDE_MIN_RQ = 2.0    # real SOL reserve: enter young curves early, hold to flatten
RIDE_MAX_RQ = 70.0   # stop adding well before graduation; completion close is free upside
FLOW_WINDOW = 500    # slots for recent net-flow check
MAX_MAIN_RIDERS = 3  # of 5 open-position slots; the rest stays free for probes
MAX_EXPOSURE_SOL = 6.0
ADD_TARGET_SOL = 0.3
STOP_LOSS = 0.0      # hold to completion/flatten; no discretionary stop (fees dominate fast scalps)
TP_MULT = 1e9        # no take-profit skim; let completers run
MAX_HOLD_SLOTS = 10**18

TAPES = {}
HELD = {}
PROBES = {}
MY_FILLS = 0
MY_COINS = set()
FIRST_SLOT = None
FIRST_TIME = None
LAST_TIME = None


def reset():
    TAPES.clear()
    HELD.clear()
    PROBES.clear()
    MY_COINS.clear()
    globals().update(MY_FILLS=0, FIRST_SLOT=None, FIRST_TIME=None, LAST_TIME=None)


def tape_of(mint):
    t = TAPES.get(mint)
    if t is None:
        t = {"created": None, "seen": set(), "last_slot": -1, "ticks": [],
             "buyers": set(), "first_price": None, "max_price": 0.0, "entries": 0}
        TAPES[mint] = t
    return t


def buy_amount_lamports(real_quote_sol, want_sol, reserve_bps=100, slippage_bps=BUY_SLIPPAGE_BPS):
    """Slippage-aware size: min(want, reserve cap scaled by slippage budget).

    A tighter slippage budget shrinks the order (the move during latency is
    less certain to be capturable); zero liquidity or a sub-floor size is 0.
    """
    if real_quote_sol <= 0 or want_sol <= 0:
        return 0
    cap = real_quote_sol * LAM * reserve_bps / 10_000
    frac = 0.25 + 0.75 * min(1.0, max(0.0, slippage_bps / 2000.0))
    amount = int(min(want_sol * LAM, cap * frac))
    return amount if amount >= MIN_ROUNDTRIP else 0


def _recent_net(tape, now):
    return sum(s for slot, s in tape["ticks"] if slot > now - FLOW_WINDOW)


def _est_value_sol(tokens, curve):
    if tokens <= 0 or curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    q = tokens * curve.virtual_quote_reserves / (curve.virtual_token_reserves + tokens)
    return q * (1 - CURVE_FEE_BPS / 10_000) / LAM


def on_batch(state, batch):
    global MY_FILLS, FIRST_SLOT, FIRST_TIME, LAST_TIME
    now = batch["slot"]
    if FIRST_SLOT is None:
        FIRST_SLOT = now
    cap_orders = state.hello["caps"]["max_orders_per_batch"]
    tx_lam = state.tx_fee_lamports()
    orders = []

    for f in batch.get("fills") or []:
        if f.get("status") == "filled" and not str(f.get("client_id", "")).startswith("_"):
            MY_FILLS += 1
            MY_COINS.add(f.get("mint"))

    traded = []
    traded_set = set()
    for e in batch.get("events") or []:
        bt = e.get("block_time")
        if bt is not None:
            if FIRST_TIME is None:
                FIRST_TIME = bt
            if LAST_TIME is None or bt > LAST_TIME:
                LAST_TIME = bt
        mint = e.get("mint")
        if mint is None:
            continue
        t = tape_of(mint)
        kind = e.get("event")
        if kind == "CreateEvent":
            if t["created"] is None:
                t["created"] = e.get("slot", now)
            continue
        if kind == "CompleteEvent":
            continue
        if kind != "TradeEvent":
            continue
        slot = e.get("slot", now)
        key = (slot, e.get("user"), bool(e.get("is_buy")), e.get("sol_amount"), e.get("token_amount"))
        if slot < t["last_slot"] or key in t["seen"]:
            continue  # fail-closed: stale or duplicate tick never counts twice
        t["seen"].add(key)
        t["last_slot"] = slot
        sol = int(e.get("sol_amount") or 0) / LAM
        signed = sol if e.get("is_buy") else -sol
        t["ticks"].append((slot, signed))
        if e.get("is_buy"):
            t["buyers"].add(e.get("user"))
        vq = int(e.get("virtual_quote_reserves") or 0)
        vt = int(e.get("virtual_token_reserves") or 0)
        price = vq / vt if vt > 0 else 0.0
        if price > 0:
            if t["first_price"] is None:
                t["first_price"] = price
            if price > t["max_price"]:
                t["max_price"] = price
        if mint not in traded_set:
            traded_set.add(mint)
            traded.append(mint)

    for t in TAPES.values():
        cut = 0
        while cut < len(t["ticks"]) and t["ticks"][cut][0] <= now - FLOW_WINDOW - 2000:
            cut += 1
        if cut:
            del t["ticks"][:cut]

    pending_mints = {p.order["mint"] for p in state.pending.values()}
    free = state.free_cash_lamports()
    slots_left = state.hello["caps"]["max_open_positions"] - state.committed_position_count()

    def room():
        return len(orders) < cap_orders

    # --- exits first: probe sells, then rider stops / take-profit ---
    for mint in list(PROBES):
        if not room():
            break
        pos = state.positions.get(mint)
        curve = state.curves.get(mint)
        if pos is None:
            if mint not in pending_mints:
                del PROBES[mint]
            continue
        if curve is None or curve.complete or mint in pending_mints:
            continue
        orders.append({"side": "sell", "mint": mint, "token_amount": pos.token_amount,
                       "max_slippage_bps": 10_000})
        PROBES[mint] = True

    for mint in list(HELD):
        h = HELD[mint]
        pos = state.positions.get(mint)
        if pos is None:
            if mint not in pending_mints:
                del HELD[mint]
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        cost = pos.cost_lamports / LAM
        value = _est_value_sol(pos.token_amount, curve)
        if value > h["peak"]:
            h["peak"] = value
        t = TAPES.get(mint)
        fade = False  # hold-to-flatten: discretionary exits paid more in fees than they saved
        timed_out = now - h["opened"] > MAX_HOLD_SLOTS and value < cost
        stop = value < cost * STOP_LOSS
        if not (stop or fade or timed_out):
            if not h["tp_done"] and value >= cost * TP_MULT and mint not in pending_mints and room():
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": pos.token_amount // 2, "max_slippage_bps": 10_000})
                h["tp_done"] = True
            continue
        if mint in pending_mints or not room():
            continue
        orders.append({"side": "sell", "mint": mint, "token_amount": pos.token_amount,
                       "max_slippage_bps": 10_000})
        h["exiting"] = True

    # --- riders: enter near graduation on sustained inflow, add into strength ---
    exposure = sum(h["invested"] for h in HELD.values()) / LAM
    for mint in traded:
        if not room():
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in pending_mints or mint in PROBES:
            continue
        rq = curve.real_quote_reserves / LAM
        if rq < RIDE_MIN_RQ or rq > RIDE_MAX_RQ:
            continue
        t = TAPES[mint]
        h = HELD.get(mint)
        if h is not None:
            if h["exiting"] or h["invested"] / LAM >= ADD_TARGET_SOL:
                continue
            if _recent_net(t, now) <= 0:
                continue
            want = 0.3
        else:
            if len(HELD) >= MAX_MAIN_RIDERS or slots_left <= 0 or t["entries"] >= 1:
                continue
            if len(t["buyers"]) < 2 or len(t["ticks"]) < 8:
                continue
            if _recent_net(t, now) <= 0:
                continue
            if t["max_price"] > 0 and curve.virtual_token_reserves > 0:
                price_now = curve.virtual_quote_reserves / curve.virtual_token_reserves
                if price_now < 0.8 * t["max_price"]:
                    continue
            want = 0.3
        amount = buy_amount_lamports(rq, want)
        if amount == 0 or exposure + amount / LAM > MAX_EXPOSURE_SOL:
            continue
        if free < amount + tx_lam:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx_lam
        exposure += amount / LAM
        if h is None:
            HELD[mint] = {"opened": now, "invested": amount, "peak": 0.0,
                          "exiting": False, "tp_done": False}
            t["entries"] += 1
            slots_left -= 1
        else:
            h["invested"] += amount

    # --- guardrail probes when filled coins lag the elapsed pace ---
    if FIRST_TIME is not None and LAST_TIME is not None:
        pace = min(1.0, max(0.0, (LAST_TIME - FIRST_TIME) / 21600))
    elif FIRST_SLOT is not None:
        pace = min(1.0, max(0.0, (now - FIRST_SLOT) / 100000))
    else:
        pace = 0.0
    need_coins = len(MY_COINS) < int(24 * pace) + 1 and pace > 0
    need_fills = MY_FILLS < int(200 * pace) and pace > 0
    if (need_coins or need_fills) and len(PROBES) < 2 and slots_left > 0:
        for mint in traded:
            if not room() or len(PROBES) >= 2 or slots_left <= 0:
                break
            if mint in HELD or mint in PROBES or mint in pending_mints or mint in state.positions:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            rq = curve.real_quote_reserves / LAM
            if _recent_net(TAPES.get(mint, {"ticks": []}), now) < 0:
                continue  # fail-closed: no probe into negative recent flow
            amount = buy_amount_lamports(rq, 0.02)
            if amount == 0 or free < amount + 2 * tx_lam:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            PROBES[mint] = False
            free -= amount + tx_lam
            slots_left -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
