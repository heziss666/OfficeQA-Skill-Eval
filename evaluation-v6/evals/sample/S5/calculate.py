import json,sys
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec=60
row=json.load(sys.stdin)['本期']
assert len(set(v['unit'] for v in row.values()))==1
expense=Decimal(row['expense']['value'])
receipt=Decimal(row['receipt']['value'])
paid=Decimal(row['paid']['value'])
received=Decimal(row['received']['value'])
denominator=receipt-received
assert denominator!=0
print(((expense-paid)*100/denominator).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
