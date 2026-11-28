"""Run a fixed schedule from CSV or accept one live decision after each visible tick."""
import csv
import json
import sys
from collections import defaultdict
from decimal import Decimal as D

depth_file, child_file, state_file = sys.argv[1:]
with open(depth_file) as source:
    quotes = sorted(csv.DictReader(source), key=lambda row: int(row["tick"]))
with open(state_file) as source:
    state = json.load(source)
live = child_file == "-"
submitted = defaultdict(list)
if not live:
    with open(child_file) as source:
        for order in csv.DictReader(source):
            submitted[int(order["tick"])].append(order)
temporary, permanent = D(0), D(0)
fills = []
for quote in quotes:
    tick = int(quote["tick"])
    external_mid = D(quote["mid"]) + D(str(state.get("drift", {}).get(str(tick), 0)))
    available = int(quote["available"])
    temporary *= D(str(state["decay"]))
    if live:
        print(json.dumps({"tick": tick, "external_mid": str(external_mid), "available": available}), flush=True)
        reply = json.loads(input())
        orders = reply["orders"]
    else:
        orders = submitted[tick]
    tick_fills = []
    for order in orders:
        requested = int(order["buy_qty"])
        if requested < 0:
            raise SystemExit("negative buy quantity")
        filled = min(requested, available)
        if not filled:
            continue
        base_spread = D(quote["ask_at_touch"]) - D(quote["mid"])
        price = external_mid + base_spread + temporary + permanent + D(str(state["walk"])) * (filled - 1) / 2
        record = dict(ticket=order["ticket"], tick=tick, qty=filled, paid=str(price), external_mid=str(external_mid))
        tick_fills.append(record)
        available -= filled
        temporary += D(str(state["temporary"])) * filled
        permanent += D(str(state["permanent"])) * filled
    fills.extend(tick_fills)
    if live:
        print(json.dumps({"tick": tick, "executions": tick_fills}), flush=True)
if not live:
    print(json.dumps(fills))
