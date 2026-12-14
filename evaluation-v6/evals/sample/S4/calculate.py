import json,sys
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec=60
row=json.load(sys.stdin)['本财年']
assert len(set(v['unit'] for v in row.values()))==1
new=Decimal(row['new']['value'])
total=Decimal(row['total']['value'])
denominator=total
assert denominator!=0
print(((new)*100/denominator).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
