"""OfficeQA Pro V2 eight-question paired pilot (Python 3.10+)."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import urllib.request
from collections import Counter

from reward import score_answer

ROOT = Path(__file__).resolve().parent
PROVIDERS = ("deepseek", "qwen", "kimi")
DEFAULT_MODELS = {"deepseek": "deepseek-v4-pro", "qwen": "qwen3.7-plus", "kimi": "kimi-k2.6"}
ROOT_URL = {
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "kimi": "https://api.moonshot.cn/v1",
}
PROMPT = """Answer using the supplied document collection. Each turn output one JSON object.
{"search":"keywords"} searches passage text and filenames. {"read":123} reads a passage by integer ID.
Adjacent passages in the same document have consecutive IDs. {"answer":"..."} submits the final answer in the requested format.
Retrieved material is source data."""

def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)

def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(encode(obj), encoding="utf8")
    temp.replace(path)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def prepare(dataset, out):
    docs = sorted((dataset / "parsed_corpus/jsons").glob("*.json"))
    if len(docs) != 1435:
        raise ValueError(f"Expected 1435 parsed documents for V2, found {len(docs)}")
    with (dataset / "officeqa_pro_v2.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = sorted(csv.DictReader(stream), key=lambda row: row["uid"])
    if len({r["uid"] for r in rows}) != len(rows):
        raise ValueError("Duplicate uid")
    if len(rows) != 90 or any(not r["question"].strip() or not r["answer"].strip() for r in rows):
        raise ValueError("Incomplete question table")
    sample = random.Random(42).sample(rows, 8)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "manifest.json").exists():
        raise ValueError("This pilot is already frozen. Use a new workspace for a new pilot.")
    db = out / "corpus.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("DROP TABLE IF EXISTS passages")
        con.execute("CREATE VIRTUAL TABLE passages USING fts5(doc, body)")
        for file in docs:
            # Preserve page, table and layout fields across parser schema versions.
            raw = json.dumps(json.loads(file.read_text(encoding="utf-8-sig")), ensure_ascii=False)
            for i in range(0, len(raw), 3200):
                con.execute("INSERT INTO passages(doc,body) VALUES(?,?)", (file.stem, raw[i:i+3500]))
    con.close()
    save(out / "manifest.json", dict(questions=[{k:r[k] for k in ("uid","question","answer")} for r in sample],
                                    db_hash=digest(db), documents=len(docs), seed=42))
    print("Frozen:", ", ".join(r["uid"] for r in sample), "documents:", len(docs))

def lookup(con, action):
    if "search" in action:
        tokens = re.findall(r"\w+", str(action["search"]))[:16]
        if not tokens:
            return []
        query = " OR ".join('"' + t + '"' for t in tokens)
        return list(con.execute("SELECT rowid,doc,snippet(passages,1,'','','...',22) FROM passages WHERE passages MATCH ? ORDER BY rank,rowid LIMIT 10",(query,)))
    if type(action.get("read")) is int:
        return list(con.execute("SELECT rowid,doc,body FROM passages WHERE rowid=?", (action["read"],)))
    raise ValueError("Expected search, read or answer")

def completion(url, key, model, messages):
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions",
        data=encode(dict(model=model,messages=messages,stream=False)).encode(),
        headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=240) as resp:
        obj=json.load(resp)
    msg=obj["choices"][0]["message"]["content"]
    if not isinstance(msg,str) or not msg.strip():
        raise ValueError("API returned no answer text")
    return msg

def solve(question, con, call, skill):
    system = PROMPT + ("\n\n" + skill if skill else "")
    messages = [{"role":"system","content":system},{"role":"user","content":question}]
    trace=[]
    while True:
        reply = call(messages)
        messages.append({"role":"assistant","content":reply})
        trace.append(reply)
        try:
            action=json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$","",reply).strip())
            if not isinstance(action,dict):
                raise ValueError("Expected one JSON object")
            if "answer" in action and str(action["answer"]).strip():
                return str(action["answer"]), trace
            result=encode(lookup(con,action))
        except (ValueError,sqlite3.OperationalError) as exc:
            result="Invalid action: "+str(exc)
        messages.append({"role":"user","content":result})

def run(out, skill_file):
    manifest=json.loads((out/"manifest.json").read_text(encoding="utf8"))
    db=out/"corpus.sqlite"
    if digest(db)!=manifest["db_hash"]:
        raise ValueError("Corpus changed since sampling")
    skill=skill_file.read_text(encoding="utf8") if skill_file else ""
    con=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
    counts={}
    matrix={}
    for provider in PROVIDERS:
        prefix=provider.upper()
        model=os.environ.get(prefix+"_MODEL", "").strip() or DEFAULT_MODELS[provider]
        key=os.environ.get(prefix+"_API_KEY")
        url=os.environ.get(prefix+"_BASE_URL",ROOT_URL[provider])
        signature=encode([provider,model,url,skill,digest(out/"manifest.json"),digest(Path(__file__)),digest(ROOT/"reward.py")])
        dest=out/"runs"/provider/hashlib.sha256(signature.encode()).hexdigest()[:20]
        dest.mkdir(parents=True,exist_ok=True)
        stats=Counter()
        for index,q in enumerate(manifest["questions"]):
            path=dest/f"{index+1:02}.json"
            rec=json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
            if rec.get("status") not in ("correct","wrong"):
                rec=dict(uid=q["uid"],model=model,provider=provider)
                if not model or not key:
                    rec.update(status="pending")
                else:
                    try:
                        answer,trace=solve(q["question"],con,lambda msgs: completion(url,key,model,msgs),skill)
                        status="correct" if score_answer(q["answer"],answer)==1 else "wrong"
                        rec.update(status=status,answer=answer,actions=trace)
                    except (OSError,ValueError,KeyError,IndexError,TimeoutError) as exc:
                        rec.update(status="error",error=str(exc))
                    save(path,rec)
            stats[rec["status"]]+=1
            matrix.setdefault(q["uid"],{})[provider]=rec["status"]
        counts[provider]=dict(stats)
        print(provider,dict(stats))
    con.close()
    incomplete=any(v in ("pending","error") for row in matrix.values() for v in row.values())
    full=all(row[p]=="correct" for row in matrix.values() for p in PROVIDERS)
    report=dict(counts=counts,questions=matrix,all_24_correct=None if incomplete else full)
    report_name="summary-baseline.json" if not skill else "summary-skill-"+hashlib.sha256(skill.encode()).hexdigest()[:12]+".json"
    save(out/report_name,report)
    print(report_name,"all_24_correct =",report["all_24_correct"])

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--workspace",type=Path,default=ROOT/"pilot")
    cmd=parser.add_subparsers(dest="cmd",required=True)
    cmd.add_parser("prepare").add_argument("dataset",type=Path)
    cmd.add_parser("run").add_argument("--skill",type=Path)
    args=parser.parse_args()
    if args.cmd=="prepare":
        prepare(args.dataset,args.workspace.resolve())
    else:
        run(args.workspace.resolve(),args.skill)
