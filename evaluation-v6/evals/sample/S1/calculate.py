import json,sys
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec=60
row=json.load(sys.stdin)['甲财年']
assert len(set(v['unit'] for v in row.values()))==1
part=Decimal(row['part']['value'])
total=Decimal(row['total']['value'])
denominator=total
assert denominator!=0
print(((part)*100/denominator).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
