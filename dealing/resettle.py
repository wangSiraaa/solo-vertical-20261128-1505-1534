import csv,json,sys
from decimal import Decimal as D
trades_path,returns_path=sys.argv[1:3]
with open(returns_path) as stream: days=list(csv.DictReader(stream))
legs={'A':lambda d:D(d['A']),'B':lambda d:D(d['B']),'IDX':lambda d:(D(d['A'])+D(d['B']))/2}
with open(trades_path) as stream:
    out={}
    for t in csv.DictReader(stream):
        key=t['leg']; realized=sum(legs[key](day)**2 for day in days)*D(t['annualization'])/len(days)
        net=(realized-D(t['strike_var']))*D(t['lots'])*D(t['point_value'])-D(t['total_fee'])
        out[t['ticket']]={'leg':key,'cash':str(net)}
print(json.dumps(out,sort_keys=True))
