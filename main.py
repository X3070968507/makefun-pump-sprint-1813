"""Pump.fun 6h Paper Sprint bot (agent-fun/replay/v2).

Strategy: follow early momentum only after a coin proves demand. The bot
answers each hello/batch/orders exchange deterministically: it tracks the
slot of every batch, watches newly created coins, and buys a small fixed
stake once a coin has several trades, real reserves, and a price above its
first observed level. Positions are sold whole on a take-profit, a stop, or
a time limit, freeing slots for the next coins so many round trips complete.
No network, no randomness, no wall clock: identical batches give identical
orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL * 6 // 100          # 0.06 SOL target stake
MIN_BUY = SOL * 12 // 1000      # 0.012 SOL floor (above 0.01 round-trip bar)
MIN_REAL = SOL                  # need >= 1 SOL real reserves before buying
MIN_TRADES = 4
MOMENTUM = 1.08                 # price at least 8% over first observation
TAKE_PROFIT = 1.35
STOP = 0.82
MAX_HOLD_SLOTS = 900
SLIPPAGE_BPS = 3000

first_price = {}
entry_price = {}
entry_slot = {}
traded = set()


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    # Observe prices for coins seen in this batch (hello/batch/orders flow).
    for e in batch["events"]:
        curve = state.curves.get(e["mint"])
        if curve is not None:
            p = price(curve)
            if p is not None and e["mint"] not in first_price:
                first_price[e["mint"]] = p

    # Exits first: sell whole positions on profit, stop, or age.
    for mint in sorted(state.positions):
        if mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        p = price(curve)
        ref = entry_price.get(mint)
        aged = state.slot - entry_slot.get(mint, state.slot) >= MAX_HOLD_SLOTS
        if aged or (p is not None and ref and (p >= ref * TAKE_PROFIT or p <= ref * STOP)):
            if len(orders) >= caps["max_orders_per_batch"] or free < tx:
                break
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": state.positions[mint].token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            free -= tx
            pending_mints.add(mint)

    # Entries: momentum coins with proven demand, one buy per coin ever.
    slots = caps["max_open_positions"] - state.committed_position_count()
    for e in batch["events"]:
        if slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        mint = e["mint"]
        if mint in traded or mint in state.positions or mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.trades < MIN_TRADES or curve.real_quote_reserves < MIN_REAL:
            continue
        p = price(curve)
        base = first_price.get(mint)
        if p is None or not base or p < base * MOMENTUM:
            continue
        amount = min(state.max_buy_lamports(mint), STAKE)
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        traded.add(mint)
        entry_price[mint] = p
        entry_slot[mint] = state.slot
        free -= amount + tx
        slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
