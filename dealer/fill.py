"""The dealer consumes a customer's leg instructions against one finite book."""
import csv
import sys
from collections import defaultdict
from decimal import Decimal as D

book_file, credits_file, instructions_file = sys.argv[1:]
with open(book_file) as f:
    book = list(csv.DictReader(f))
for row in book:
    row["left"] = int(row["base_capacity"])
balances = defaultdict(D)
with open(credits_file) as f:
    for row in csv.DictReader(f):
        balances[row["payer"], row["currency"]] += D(row["amount"])
writer = csv.writer(sys.stdout)
writer.writerow(("ticket", "payer", "currency", "amount"))
with open(instructions_file) as f:
    for step in csv.DictReader(f):
        payer, pair, side = step["payer"], step["pair"], step["side"]
        if side not in {"bid", "ask"}:
            raise ValueError("dealer side must be bid or ask")
        base, counter = pair.split("/")
        requested = int(step["base_qty"])
        if requested < 1:
            raise ValueError("base_qty must be positive")
        offers = sorted((r for r in book if r["pair"] == pair and r["side"] == side and r["tick"] == step["tick"]),
                        key=lambda r:D(r["counter_per_base"]), reverse=side=="bid")
        plan = []
        left = requested
        for row in offers:
            unit = int(row["min_base"])
            size = min(left,row["left"])//unit*unit
            if size:
                plan.append((row,size)); left -= size
        if left:
            continue
        counter_amount = sum(D(row["counter_per_base"])*size for row,size in plan)
        source, amount, target, proceeds = (base,D(requested),counter,counter_amount) if side=="bid" else (counter,counter_amount,base,D(requested))
        if balances[payer,source]<amount:
            continue
        balances[payer,source]-=amount;balances[payer,target]+=proceeds
        for row,size in plan:
            row["left"]-=size
        writer.writerow((step["ticket"],payer,source,-amount))
        writer.writerow((step["ticket"],payer,target,proceeds))
