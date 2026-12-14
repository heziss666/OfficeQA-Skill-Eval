import json,sys
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec=60
row=json.load(sys.stdin)['本期']
assert len(set(v['unit'] for v in row.values()))==1
repairs=Decimal(row['repairs']['value'])
patrol=Decimal(row['patrol']['value'])
total=Decimal(row['total']['value'])
denominator=total
assert denominator!=0
print(((repairs+patrol)*100/denominator).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
