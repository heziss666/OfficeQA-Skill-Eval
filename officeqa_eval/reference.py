"""Task-specific evidence builder for audited split financial tables."""

import re
import time
from decimal import Decimal as D

from .io import read, sha
from .replay import compute


def cells(t):
    return [
        re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        for row in re.findall(r"<tr>(.*?)</tr>", t["content"], re.S)
    ]


def build(root, spec, entry):
    started = time.perf_counter()
    sources = []
    facts = []
    relations = []
    paths = []
    conflicts = []

    def derive(ids, op, val, key, y):
        facts.append(
            dict(
                id=key,
                kind="derived",
                period=y,
                inputs=ids,
                operation=op,
                value=str(val),
                unit=spec["unit"],
                status="verified",
            )
        )
        relations.append(
            dict(
                type="derived_from", target=key, inputs=ids, status="verified", basis=op
            )
        )

    for doc in spec["documents"]:
        tag = doc["year"]
        (p,) = list(
            (root / "data/parsed_corpus/jsons").glob(
                "govinfo_receipts__" + tag + "__*.json"
            )
        )
        pdf = root / "data/pdfs" / (p.stem + ".pdf")
        by_id = {
            str(el["id"]): el
            for el in read(p)["document"]["elements"]
            if el["type"] == "table"
        }
        ts = [by_id[i] for i in doc["tables"]]
        if [t["bbox"][0]["page_id"] + 1 for t in ts] != doc["pages"]:
            raise ValueError("source locator changed")
        sources.append(
            dict(
                id=tag,
                file=p.stem,
                json_sha256=sha(p),
                pdf_sha256=sha(pdf),
                official_index=p.stem in entry["source_docs"],
                pages=doc["pages"],
                tables=doc["tables"],
                headers=[re.findall("<th[^>]*>(.*?)</th>", t["content"]) for t in ts],
                alignment=doc["offset"],
            )
        )
        if doc.get("approved_hashes") != [
            sources[-1][key] for key in ("json_sha256", "pdf_sha256")
        ]:
            raise ValueError("unreviewed_source_version")
        left, right = map(cells, ts)
        diff = {}
        detail = {}
        for y in spec["periods"]:
            (i,) = [j for j, row in enumerate(left) if row and row[0].endswith(y)]
            values = []
            ids = []
            for k, col in enumerate(spec["columns"]):
                page = int(k >= doc["left"])
                ri = i + page * doc["offset"]
                ci = k - doc["left"] if page else k + 4
                raw = (right if page else left)[ri][ci].strip()
                if not re.fullmatch(r"[\d,]+ \d\d", raw):
                    raise ValueError("unrecognized money " + y)
                v = D(raw.replace(",", "").replace(" ", "."))
                fid = f"{tag}.{y}.{col}"
                facts.append(
                    dict(
                        id=fid,
                        kind="disclosed",
                        period=y,
                        metric=col,
                        source=tag,
                        unit=spec["unit"],
                        value=str(v),
                        raw=raw,
                        locator=dict(
                            pdf_page=doc["pages"][page],
                            table=doc["tables"][page],
                            html_row=ri + 1,
                            cell=ci + 1,
                        ),
                        status="verified",
                    )
                )
                values.append(v)
                ids.append(fid)
            delta = sum(values[:-1]) - values[-1]
            relations.append(
                dict(
                    type="component_of",
                    inputs=ids[:-1],
                    target=ids[-1],
                    basis="paired expenditure headers, same CY row and sum check",
                    source=tag,
                    status="conflict" if delta else "verified",
                    difference=str(delta),
                )
            )
            if delta:
                conflicts.append(
                    dict(source=tag, period=y, excess=str(delta), affected=ids[1:-1])
                )
                for x in facts[-len(ids) + 1 : -1]:
                    x["status"] = "pending"
            diff[y] = str(values[-1] - values[0])
            derive([ids[-1], ids[0]], "subtract", diff[y], f"{tag}.{y}.difference", y)
            if not delta:
                detail[y] = str(sum(values[1:-1]))
                derive(ids[1:-1], "sum", detail[y], f"{tag}.{y}.sum", y)

        for method, series in [("difference", diff), ("sum", detail)]:
            ok = len(series) == len(spec["periods"])
            paths.append(
                dict(
                    source=tag,
                    method=method,
                    values=series,
                    formula=spec["formula"],
                    inputs=[f"{tag}.{y}.{method}" for y in series],
                    status="verified" if ok else "incomplete",
                    result=compute(series.values(), spec["formula"])["value"]
                    if ok
                    else None,
                )
            )
    if not paths:
        raise ValueError("no sources")
    agreed = all(
        path["values"] == paths[0]["values"]
        for path in paths
        if path["status"] == "verified"
    )
    for path in paths:
        if path["status"] == "verified":
            for y, val in path["values"].items():
                if path is not paths[0] and val == paths[0]["values"][y]:
                    relations.append(
                        dict(
                            type="equivalent_to",
                            inputs=[f"{path['source']}.{y}.{path['method']}"],
                            target=f"{paths[0]['source']}.{y}.difference",
                            basis="matching CY, reporting entity, exclusion, header and annual value",
                            status="verified",
                        )
                    )
    review = dict(
        status="verified" if agreed else "pending",
        disputed=not agreed,
        scope="annual difference, matched independent source and balanced details only",
        conflicts=conflicts,
        official_agreement=D(paths[0]["result"]) == D(entry["answer"]),
        human_review=False,
        reviewer="Codex PDF inspection + deterministic checks",
        human_needed="conflicting details and independent sign-off",
        cost=dict(
            extracted=sum(x["kind"] == "disclosed" for x in facts),
            build_seconds=time.perf_counter() - started,
            human_seconds=None,
            assistant_seconds=None,
            tokens=None,
            reusable="reference.cells, replay.compute",
        ),
    )
    return dict(
        task={
            **spec,
            "question": entry["question"],
            "official_locators": entry["source_docs"],
        },
        sources=sources,
        facts=facts,
        relations=relations,
        solution_paths=paths,
        review=review,
    )
