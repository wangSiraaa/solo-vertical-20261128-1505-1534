import csv,collections,sys,json
from decimal import Decimal as D
dealing,bank,warrants=sys.argv[1:]
funds=collections.defaultdict(D)
for f in [bank,dealing]:
    with open(f) as stream:
        for r in csv.DictReader(stream):
            funds[r['payer'],r['currency']]+=D(r['amount'])
with open(warrants) as stream:
    for w in csv.DictReader(stream):
        k=w['payer'],w['currency']; cash=int(w['amount']); denom=int(w['denomination'])
        if cash<=0 or cash%denom or funds[k]<cash: raise SystemExit('unfunded or indivisible '+w['payment'])
        funds[k]-=cash
print(json.dumps({a+'-'+b:(int(n) if n==int(n) else str(n)) for (a,b),n in sorted(funds.items())}))
