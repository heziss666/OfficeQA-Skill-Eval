import json,sys
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec=60
row=json.load(sys.stdin)['今年']
assert len(set(v['unit'] for v in row.values()))==1
service=Decimal(row['service']['value'])
gross=Decimal(row['gross']['value'])
bridge=Decimal(row['bridge']['value'])
denominator=gross-bridge
assert denominator!=0
print(((service)*100/denominator).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
