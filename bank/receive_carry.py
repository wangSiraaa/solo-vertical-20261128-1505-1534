"""Cashier receives proposed follow-up warrants using yesterday's actual bank balances and paid warrants."""
import csv, json, sys
from collections import defaultdict
from decimal import Decimal as D
close_file, first_file, demands_file, follow_file = sys.argv[1:]
with open(close_file) as f:
    balances = {k: D(str(v)) for k,v in json.load(f).items()}
with open(demands_file) as f:
    desk = json.load(f)
paid, seen = defaultdict(D), set()
with open(first_file) as f:
    for line in csv.DictReader(f):
        if line["payment"] in seen: raise ValueError("duplicate first-day payment")
        seen.add(line["payment"])
        if line["payment"] in desk["opening_orders"]:
            order = desk["opening_orders"][line["payment"]]
            if (order["payer"],order["currency"]) != (line["payer"],line["currency"]): raise ValueError("wrong first-day owner")
            paid[line["payment"]] = D(line["amount"])
receipts=[]
with open(follow_file) as f:
    for line in csv.DictReader(f):
        cid = line["claim"]
        # The customer can re-submit an earlier warrant without a second transfer.
        if cid in seen: continue
        claim=desk["new_claims"][cid]; order=desk["opening_orders"][claim["ref"]]
        if (claim["payer"],claim["payee"])!=(order["payer"],order["payee"]): raise ValueError("payer/payee mismatch")
        key=order["payer"]+"-"+order["currency"]
        amt=D(line["amount"]); bound=min(balances.get(key,D(0)), D(order["desired_amount"])-paid[claim["ref"]])
        if amt<=0 or amt>bound or amt % D(claim["denomination"]): raise ValueError("unfunded, overpaid or indivisible")
        seen.add(cid); paid[claim["ref"]]+=amt; balances[key]-=amt
        receipts.append({"claim":cid,"ref":claim["ref"],"amount":str(amt)})
print(json.dumps({"receipts":receipts,"paid":{k:str(v) for k,v in paid.items()},"balances":{k:str(v) for k,v in balances.items()}},sort_keys=True))
