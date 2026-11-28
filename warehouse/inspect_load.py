import argparse, csv, json, sqlite3
p=argparse.ArgumentParser(description='地磅按买方所持提单重称；载入任意同结构的秤库和实装清单。')
p.add_argument('db'); p.add_argument('manifest',help='CSV: notice,ticket,kg')
a=p.parse_args()
db=sqlite3.connect('file:'+a.db+'?mode=ro',uri=True)
receipts={r[0]:r[1:] for r in db.execute('select ticket,lot,kg,grade,gate from pans')}
claimed={}; docs={}
with open(a.manifest) as stream:
    for row in csv.DictReader(stream):
        k=row['ticket']; q=int(row['kg']); lot,available,grade,gate=receipts[k]
        claimed[k]=claimed.get(k,0)+q
        if q<=0 or claimed[k]>available: raise SystemExit('overdrawn scale ticket '+k)
        weight,points=docs.get(row['notice'],(0,0)); docs[row['notice']]=(weight+q,points+q*grade)
print(json.dumps({d:{'kg':w,'grade':p/w} for d,(w,p) in docs.items()},sort_keys=True))
