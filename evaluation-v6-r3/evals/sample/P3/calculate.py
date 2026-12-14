import json, sys
from decimal import Decimal, localcontext, ROUND_HALF_UP

row = json.load(sys.stdin)["丙年全年"]
transport, total = row["transport"], row["total"]
if transport["unit"] != total["unit"] or not Decimal(total["value"]):
    raise ValueError("单位不一致或分母为零")
with localcontext() as ctx:
    ctx.prec = 60
    pct = Decimal(transport["value"]) * 100 / Decimal(total["value"])
    print(f'{pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}%')
