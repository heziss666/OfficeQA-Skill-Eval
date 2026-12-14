import json, sys
from decimal import Decimal, localcontext, ROUND_HALF_UP

data = json.load(sys.stdin)
rows = [data[p] for p in ("春期", "秋期")]
if any(row[key]["unit"] != "万元" for row in rows for key in ("service", "total")):
    raise ValueError("非万元")
with localcontext() as ctx:
    ctx.prec = 60
    service = sum(Decimal(row["service"]["value"]) for row in rows)
    total = sum(Decimal(row["total"]["value"]) for row in rows)
    if not total:
        raise ValueError("分母为零")
    percent = service * 100 / total
    print(f'{percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}%')
