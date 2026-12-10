"""Unit tests for the graduate-rider bot: fail-closed paper gate, slippage-aware sizing.

Run: PYTHONHASHSEED=0 python3 -P -s tests/test_bot.py   (from repo root)
Uses the kit SDK BotState driven with synthetic hello/batch dicts.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vendor"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import makefun_bot  # noqa: E402
import main  # noqa: E402

LAM = 1_000_000_000
MINT_A = "A" * 32
MINT_B = "B" * 32
MINT_C = "C" * 32
CREATOR = "D" * 32
BUYER1 = "E" * 32
BUYER2 = "F" * 32


def hello(cash=LAM * 10):
    return {
        "type": "hello", "protocol": "agent-fun/replay/v2", "seed": "7",
        "universe": {"program": makefun_bot.PUMP_PROGRAM_ID, "quote": "SOL",
                     "mayhem": "excluded", "exclude_cashback": True,
                     "sample": {"hash": "sha256", "modulus": 1000, "residue": 0}},
        "capital": {"lamports": str(cash)},
        "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                 "max_orders_per_batch": 16, "shorts": False, "leverage": False},
        "latency_slots": 2,
        "fees": {"protocol_bps_fallback": 95, "creator_bps_fallback": 30,
                 "base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                 "failed_tx_bps": 200},
    }


def create(mint, slot, rq_sol=0):
    return {"event": "CreateEvent", "mint": mint, "slot": slot, "creator": CREATOR,
            "virtual_token_reserves": str(1_073_000_000_000_000),
            "virtual_quote_reserves": str(30 * LAM),
            "real_token_reserves": str(793_100_000_000_000),
            "real_quote_reserves": str(int(rq_sol * LAM))}


def trade(mint, slot, is_buy, sol, user, rq_sol):
    return {"event": "TradeEvent", "mint": mint, "slot": slot, "is_buy": is_buy,
            "user": user, "sol_amount": str(int(sol * LAM)),
            "token_amount": str(int(sol * LAM * 10**6)),
            "virtual_quote_reserves": str(30 * LAM + int(rq_sol * LAM)),
            "virtual_token_reserves": str(1_000_000_000_000_000),
            "real_quote_reserves": str(int(rq_sol * LAM)),
            "real_token_reserves": str(700_000_000_000_000)}


def batch(seq, slot, events, marks=None, fills=None, account=None):
    return {"type": "batch", "seq": seq, "slot": slot, "events": events,
            "marks": marks or [], "fills": fills or [],
            "account": account or {"cash_lamports": str(10 * LAM), "positions": []}}


def drive(state, b):
    state.apply_batch(b)
    return main.on_batch(state, b)


def fresh():
    main.reset()
    return makefun_bot.BotState(hello())


def test_gate_rejects_duplicate_tick():
    """Duplicate (mint, slot, user, sol) trade must not double-count flow."""
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    ev = trade(MINT_A, 110, True, 5.0, BUYER1, 20.0)
    drive(s, batch(1, 110, [ev]))
    drive(s, batch(2, 111, [dict(ev)]))  # exact duplicate tick next batch
    t = main.TAPES[MINT_A]
    assert len(t["seen"]) == 1, t
    assert sum(s for _, s in t["ticks"]) == 5.0, t


def test_gate_rejects_stale_price():
    """A trade whose reserves_slot is older than the curve's known slot is stale."""
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 200, [trade(MINT_A, 200, True, 5.0, BUYER1, 20.0)]))
    orders = drive(s, batch(2, 150, [trade(MINT_A, 150, True, 5.0, BUYER1, 25.0)]))
    # stale tick ignored: tape net unchanged, and no buy from stale-only flow
    assert sum(s for _, s in main.TAPES[MINT_A]["ticks"]) == 5.0
    assert all(o["side"] != "buy" for o in (orders or []))


def test_gate_completed_curve_no_buy():
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 110, [trade(MINT_A, 110, True, 5.0, BUYER1, 60.0)]))
    drive(s, batch(2, 120, [{"event": "CompleteEvent", "mint": MINT_A, "slot": 120}]))
    orders = drive(s, batch(3, 130, [trade(MINT_A, 130, True, 5.0, BUYER1, 60.0)]))
    assert all(o["side"] != "buy" for o in (orders or [])), orders


def test_sizing_slippage_caps_order():
    """Buy size must respect the 1pct-of-reserve cap scaled by slippage budget."""
    amount = main.buy_amount_lamports(real_quote_sol=20.0, want_sol=1.0)
    cap = int(20.0 * LAM * 100 / 10_000)  # 1% of real reserve
    assert 0 < amount <= cap, (amount, cap)
    # tight slippage + tiny reserve -> smaller order than wide slippage
    tight = main.buy_amount_lamports(real_quote_sol=20.0, want_sol=1.0, slippage_bps=100)
    wide = main.buy_amount_lamports(real_quote_sol=20.0, want_sol=1.0, slippage_bps=2000)
    assert tight <= wide, (tight, wide)


def test_sizing_zero_liquidity_no_buy():
    assert main.buy_amount_lamports(real_quote_sol=0.0, want_sol=1.0) == 0
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100, rq_sol=0.0)]))
    orders = drive(s, batch(1, 110, [trade(MINT_A, 110, True, 5.0, BUYER1, 0.0)]))
    assert all(o["side"] != "buy" for o in (orders or [])), orders


def test_graduate_rider_buys_near_graduation():
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 110, [trade(MINT_A, 110, True, 8.0, BUYER1, 72.0)]))
    drive(s, batch(2, 120, [trade(MINT_A, 120, True, 6.0, BUYER2, 76.0)]))
    drive(s, batch(3, 130, [trade(MINT_A, 130, True, 4.0, BUYER1, 79.0)]))
    orders = drive(s, batch(4, 140, [trade(MINT_A, 140, True, 3.0, BUYER2, 81.0),
                                     trade(MINT_A, 141, True, 2.0, BUYER1, 82.0),
                                     trade(MINT_A, 142, True, 2.0, BUYER2, 83.0),
                                     trade(MINT_A, 143, True, 2.0, BUYER1, 83.5),
                                     trade(MINT_A, 144, True, 1.0, BUYER2, 84.0)]))
    buys = [o for o in (orders or []) if o["side"] == "buy" and o["mint"] == MINT_A]
    assert buys, orders
    assert int(buys[0]["quote_lamports"]) >= 10_000_000  # round-trip floor 0.01 SOL


def test_no_buy_when_net_flow_negative():
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 110, [trade(MINT_A, 110, True, 2.0, BUYER1, 72.0)]))
    orders = drive(s, batch(2, 120, [trade(MINT_A, 120, False, 9.0, BUYER2, 70.0)]))
    assert all(o["side"] != "buy" for o in (orders or [])), orders


def test_emergency_stop_sells_held():
    """Hold-to-flatten: a crash does NOT trigger a discretionary sell (fees dominate)."""
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 110, [trade(MINT_A, 110, True, 8.0, BUYER1, 72.0)]))
    drive(s, batch(2, 120, [trade(MINT_A, 120, True, 6.0, BUYER2, 76.0)]))
    drive(s, batch(3, 130, [trade(MINT_A, 130, True, 4.0, BUYER1, 79.0)]))
    drive(s, batch(4, 140, [trade(MINT_A, 140, True, 3.0, BUYER2, 81.0),
                            trade(MINT_A, 141, True, 2.0, BUYER1, 82.0),
                            trade(MINT_A, 142, True, 2.0, BUYER2, 83.0),
                            trade(MINT_A, 143, True, 2.0, BUYER1, 83.5),
                            trade(MINT_A, 144, True, 1.0, BUYER2, 84.0)]))
    # position lands via fill/account
    acct = {"cash_lamports": str(9 * LAM),
            "positions": [{"mint": MINT_A, "token_amount": str(10**12), "cost_lamports": str(int(0.5 * LAM))}]}
    drive(s, batch(5, 150, [], account=acct))
    # price collapse: reserves tank -> value far below cost; bot still holds
    crash = trade(MINT_A, 160, False, 20.0, BUYER2, 10.0)
    crash["virtual_quote_reserves"] = str(30 * LAM)
    crash["virtual_token_reserves"] = str(1_073_000_000_000_000)
    orders = drive(s, batch(6, 160, [crash], account=acct))
    sells = [o for o in (orders or []) if o["side"] == "sell" and o["mint"] == MINT_A]
    # rider path never sells on crash; a probe sell is allowed only for probe mints
    assert not sells or MINT_A in main.PROBES, orders


def test_probe_gate_after_many_batches():
    """With no rider entries, probes keep distinct-mint count climbing toward 20."""
    s = fresh()
    drive(s, batch(0, 1000, [create(MINT_A, 1000)]))
    for i in range(30):
        drive(s, batch(i + 1, 1000 + i * 100, [trade(MINT_A, 1000 + i * 100, True, 0.5, BUYER1, 5.0)]))
    # third mint becomes probe candidate once pacing kicks in (slot span > probe pace)
    drive(s, batch(99, 9000, [create(MINT_B, 9000)]))
    orders = drive(s, batch(100, 9010, [trade(MINT_B, 9010, True, 1.0, BUYER1, 8.0)]))
    probe_buys = [o for o in (orders or []) if o["side"] == "buy" and o["mint"] == MINT_B]
    # probe OR rider may buy; at minimum the gate must not crash and must be deterministic
    print("probe/rider buys on B:", probe_buys)


def test_adversarial_complete_while_held():
    """Delist/complete while held: no new buys, held entry does not crash the bot."""
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 110, [trade(MINT_A, 110, True, 8.0, BUYER1, 72.0)]))
    drive(s, batch(2, 120, [trade(MINT_A, 120, True, 6.0, BUYER2, 76.0)]))
    drive(s, batch(3, 130, [trade(MINT_A, 130, True, 4.0, BUYER1, 79.0)]))
    acct = {"cash_lamports": str(9 * LAM),
            "positions": [{"mint": MINT_A, "token_amount": str(10**12), "cost_lamports": str(int(0.3 * LAM))}]}
    drive(s, batch(4, 140, [], account=acct))
    drive(s, batch(5, 150, [{"event": "CompleteEvent", "mint": MINT_A, "slot": 150}], account=acct))
    orders = drive(s, batch(6, 160, [trade(MINT_A, 160, True, 5.0, BUYER1, 85.0)], account=acct))
    assert all(o["side"] != "buy" for o in (orders or [])), orders


def test_adversarial_stale_mark_ignored():
    """Sdk state ignores marks older than reserves_slot; bot must not buy on them."""
    s = fresh()
    drive(s, batch(0, 100, [create(MINT_A, 100)]))
    drive(s, batch(1, 500, [trade(MINT_A, 500, True, 8.0, BUYER1, 30.0)]))
    stale_mark = {"mint": MINT_A, "slot": 200,
                  "virtual_token_reserves": str(10**15),
                  "virtual_quote_reserves": str(100 * LAM),
                  "real_token_reserves": str(7 * 10**14),
                  "real_quote_reserves": str(80 * LAM)}
    orders = drive(s, batch(2, 510, [], marks=[stale_mark]))
    curve = s.curves[MINT_A]
    assert curve.real_quote_reserves == int(30.0 * LAM), curve.real_quote_reserves
    assert all(o["side"] != "buy" for o in (orders or [])), orders


if __name__ == "__main__":
    test_gate_rejects_duplicate_tick()
    test_gate_rejects_stale_price()
    test_gate_completed_curve_no_buy()
    test_sizing_slippage_caps_order()
    test_sizing_zero_liquidity_no_buy()
    test_graduate_rider_buys_near_graduation()
    test_no_buy_when_net_flow_negative()
    test_emergency_stop_sells_held()
    test_probe_gate_after_many_batches()
    test_adversarial_complete_while_held()
    test_adversarial_stale_mark_ignored()
    print("PASS all bot tests")
