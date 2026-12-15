"""Local intervention on a period vector only. No program supplied by an agent is run."""

from decimal import ROUND_HALF_UP
from decimal import Decimal as D


def compute(values, formula):
    xs = sorted(D(str(x)) for x in values)
    if not xs or not all(x.is_finite() for x in xs):
        raise ValueError("invalid values")
    digits = formula["digits"]
    frac = D(formula.get("trim", 0))
    n = len(xs)
    k = formula.get(
        "drop",
        round(n * float(frac)) if formula.get("count") == "round" else int(n * frac),
    )
    if not 0 <= 2 * k < n:
        raise ValueError("incompatible trim")
    used = xs[k : n - k]
    if formula["arithmetic"] == "float":
        value = D(str(round(sum(map(float, used)) / len(used), digits)))
    elif formula["arithmetic"] == "decimal":
        value = (sum(used) / len(used)).quantize(
            D(1).scaleb(-digits), rounding=ROUND_HALF_UP
        )
    else:
        raise ValueError("unrecognized numeric convention")
    return {"value": str(value), "drop_each": k, "kept": [str(x) for x in used]}


def replay(actual, ref):
    result = {
        "status": "unsupported",
        "method": "reviewed formula reconstruction, never execute participant code",
        "arms": {},
    }

    def stop(reason):
        result["reason"] = reason
        return result

    if (
        not actual
        or not actual.get("formula")
        or not actual.get("values")
        or actual.get("output") is None
    ):
        return stop("missing_calculation")
    arms = result["arms"]
    result["actual"] = actual
    try:
        arms["A"] = compute(actual["values"].values(), actual["formula"])
        if D(arms["A"]["value"]) != D(actual["output"]):
            return stop("original_not_reproduced")
        if (
            not ref
            or ref["review"]["status"] != "verified"
            or ref["review"].get("disputed")
        ):
            return stop("reference_pending_or_disputed")
        path = ref["solution_paths"][0]
        if path["status"] != "verified":
            return stop("path_not_verified")
        result["path"] = path
        arms["D"] = compute(path["values"].values(), path["formula"])
        target = D(path["result"])
        if D(arms["D"]["value"]) != target:
            return stop("reference_not_reproduced")
        if actual["unit"] != ref["task"]["unit"] or set(actual["values"]) != set(
            path["values"]
        ):
            return stop("incompatible_scope")
        arms["B"] = compute(path["values"].values(), actual["formula"])
        arms["C"] = compute(actual["values"].values(), path["formula"])
        for x in arms.values():
            x["absolute_error"] = str(abs(D(x["value"]) - target))

        def err(k):
            return D(arms[k]["absolute_error"])

        result.update(
            status="ok",
            input_effect=str(err("A") - err("B")),
            formula_effect=str(err("A") - err("C")),
            input_sufficient=bool(err("A") and not err("B")),
            formula_sufficient=bool(err("A") and not err("C")),
            same_trim=arms["A"]["drop_each"] == arms["D"]["drop_each"],
            changed_periods=[
                y for y, v in path["values"].items() if D(v) != D(actual["values"][y])
            ],
        )
        return result
    except (KeyError, ArithmeticError, ValueError, TypeError) as exc:
        return stop("unsupported_inputs:" + type(exc).__name__)
