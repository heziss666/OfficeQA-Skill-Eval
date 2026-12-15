"""Read DSH v4 without deserializing opaque provider state or exporting private messages."""

import json
import re

from .io import digest, ratio


def native(path):
    import zstandard

    with (
        path.open("rb") as fh,
        zstandard.ZstdDecompressor().stream_reader(fh) as stream,
    ):
        return [json.loads(line) for line in stream.read().splitlines() if line.strip()]


def text(message):
    return "".join(
        k.get("text", "") for k in message.get("content", []) if k.get("type") == "text"
    )


def span(intervals):
    intervals = sorted(
        (a, b) for a, b in intervals if a is not None and b is not None and a <= b
    )
    if not intervals:
        return None
    end = intervals[0][0]
    total = 0
    for a, b in intervals:
        total += max(0, b - max(a, end))
        end = max(end, b)
    return total


def parse(raw, session):
    byseq = {}
    warn = []
    dups = 0
    headers = set()
    for row, e in enumerate(raw, 1):
        if e["type"] == "session":
            headers.add(e.get("id"))
            continue
        n = e["seq"]
        if n in byseq:
            if byseq[n][1] != e:
                raise ValueError("conflicting_seq")
            dups += 1
        else:
            byseq[n] = (row, e)
    if not byseq:
        raise ValueError("empty trace")
    if len(headers) > 1:
        raise ValueError("multiple_sessions")
    events = []
    if max(byseq) - min(byseq) + 1 != len(byseq):
        warn.append("sequence_gap")
    calls = {}
    returns = {}
    steps = {}
    msgs = []
    tool_request = {}
    prompts = []
    model = None
    effort = None
    for n, (row, e) in sorted(byseq.items()):
        k = e["type"]
        d = e.get("data", {})
        m = d.get("message", {})
        key = d.get("turn"), d.get("step")
        if k == "request/header":
            cfg = d["header"]["config"]
            model = cfg.get("model")
            effort = cfg.get("reasoningEffort")
        if k == "user/message" and d.get("source", {}).get("kind") == "user":
            prompts.append(text(d))
        if k == "step/start":
            steps[key] = len(steps) + 1
        if k not in {
            "turn/start",
            "turn/end",
            "step/start",
            "step/end",
            "assistant/message",
            "assistant/attempt",
            "tool/call",
            "tool/result",
            "llm/retry",
            "llm/retry-started",
            "request/header",
            "user/message",
        }:
            continue
        v = dict(
            id=f"{session}:{n}",
            seq=n,
            row=row,
            kind=k,
            time_ms=e.get("time"),
            turn=key[0],
            step=key[1],
            display_step=steps.get(key),
            origin="observed",
        )
        events.append(v)
        if k == "turn/end":
            v["finish"] = d["reason"]["kind"]
        if k == "llm/retry-started" or k == "llm/retry":
            v["retry_id"] = d.get("retryId")
        if k.startswith("assistant/"):
            v["request_link"] = dict(
                turn=key[0], step=key[1], attempt_seq=n, origin="derived"
            )
            v["usage"] = d.get("usage")
            v["first_chunk_ms"] = next(
                (c["time"] for c in d.get("stream", []) if "time" in c), None
            )
            if k == "assistant/message":
                v["_text"] = text(m)
                v["calls"] = [q["id"] for q in m["content"] if q["type"] == "tool-call"]
                for cid in v["calls"]:
                    tool_request[cid] = v["id"]
                msgs.append(v)
        if k == "tool/call":
            cid = d["callId"]
            args = d.get("arguments")
            try:
                args = json.loads(args) if isinstance(args, str) else args
            except ValueError:
                args = None
            if not isinstance(args, dict):
                warn.append("arguments:" + v["id"])
                args = {}
            if cid in calls:
                raise ValueError("duplicate_call_id")
            v.update(
                call_id=cid,
                tool=d["name"],
                _args=args,
                args_hash=digest(args),
                keys=list(args),
                status="missing",
            )
            calls[cid] = v
            if args.get("file_path"):
                v["artifact_suffix"] = (
                    str(args["file_path"]).split(".")[-1][-6:]
                    if "." in str(args["file_path"])
                    else None
                )
            if v["tool"] == "write" and "content" in args:
                v["write_hash"] = digest(args["content"])
        if k == "tool/result":
            cid = m["toolCallId"]
            if cid in returns:
                raise ValueError("duplicate_result")
            returns[cid] = v
            out = text(m)
            v.update(
                call_id=cid,
                _out=out,
                output_hash=digest(m["content"]),
                output_chars=len(out),
                status="error" if m.get("isError") else "ok",
                possibly_truncated=bool(
                    re.search("truncated|output omitted", out, re.I)
                ),
            )
    # Raw request IDs are absent. Retry/response association is step-local.
    pending = {}
    for event in events:
        key = event["turn"], event["step"]
        if event["kind"] == "llm/retry-started":
            pending[key] = event["id"]
        if event["kind"].startswith("assistant/"):
            event["request_link"]["retry_event"] = pending.pop(key, None)
    for cid, v in calls.items():
        w = returns.get(cid)
        v.update(request=tool_request.get(cid), result=None, end_ms=None, _out="")
        if w is None:
            warn.append("missing_result:" + v["id"])
            continue
        if w["seq"] < v["seq"]:
            warn.append("result_before_call:" + v["id"])
            continue
        v.update(
            result=w["id"], status=w["status"], end_ms=w["time_ms"], _out=w["_out"]
        )
    for cid in returns.keys() - calls.keys():
        warn.append("orphan_return:" + returns[cid]["id"])
    turns = [x for x in events if x["kind"] == "turn/end"]
    finish = turns[-1]["finish"] if turns else "incomplete"
    last = msgs[-1] if msgs and not msgs[-1]["calls"] else {}
    return dict(
        session=session,
        events=events,
        quality=dict(
            warnings=warn,
            duplicates=dups,
            tools=len(calls),
            paired=sum(bool(x["result"]) for x in calls.values()),
            steps=len(steps),
            messages=len(msgs),
        ),
        model=model,
        effort=effort,
        finish=finish,
        final=last.get("id"),
        answer=last.get("_text", ""),
        _prompts=prompts,
        _calls=list(calls.values()),
    )


def export(trace):
    return {
        **{k: v for k, v in trace.items() if k not in ("events", "_prompts", "_calls")},
        "events": [
            {k: v for k, v in x.items() if not k.startswith("_")}
            for x in trace["events"]
        ],
    }


def efficiency(t, legacy=None, elapsed=None):
    ev = t["events"]

    def of(k):
        return [x for x in ev if x["kind"] == k]

    calls = t["_calls"]
    msgs = of("assistant/message")
    fields = [
        "totalTokens",
        "inputTokens",
        "outputTokens",
        "cacheReadTokens",
        "cacheWriteTokens",
    ]

    def total(rows, key):
        vals = [
            v["usage"][key] for v in rows if (v.get("usage") or {}).get(key) is not None
        ]
        return sum(vals) if vals else None

    usage = {key: total(msgs, key) for key in fields}
    ends = of("step/end")
    old = [x for x in legacy or [] if x.get("phase") == "step_end"]
    old_usage = {k: total(old, k) for k in fields}
    tokens = usage["totalTokens"]
    hist = old_usage["totalTokens"]
    diffs = []
    if old:
        if len(old) != len(ends):
            raise ValueError("step_count_drift")
        index = {(x["turn"], x["step"]): x for x in msgs}
        for step, prior in zip(ends, old):
            msg = index.get((step["turn"], step["step"]), {})
            a = (msg.get("usage") or {}).get("totalTokens")
            b = (prior.get("usage") or {}).get("totalTokens")
            if a != b:
                diffs.append(
                    dict(
                        step=step["display_step"],
                        ref=msg.get("id", step["id"]),
                        native=a,
                        legacy=b,
                        reason="legacy_usage_missing" if b is None else "different",
                    )
                )
    turns = {x["turn"]: x["time_ms"] for x in of("turn/start")}
    periods = [(turns.get(x["turn"]), x["time_ms"]) for x in of("turn/end")]
    active = span(periods) if len(periods) == len(turns) else None
    wall = (
        periods[-1][1] - min(turns.values())
        if periods
        and turns
        and None not in turns.values()
        and periods[-1][1] is not None
        and len(periods) == len(turns)
        else None
    )
    tools = [
        (x["time_ms"], x["end_ms"])
        for x in calls
        if x["end_ms"] is not None
        and x["time_ms"] is not None
        and x["end_ms"] >= x["time_ms"]
    ]
    streams = [(x["first_chunk_ms"], x["time_ms"]) for x in msgs]
    step_starts = {(x["turn"], x["step"]): x["time_ms"] for x in of("step/start")}
    proxies = [(step_starts.get((m["turn"], m["step"])), m["time_ms"]) for m in msgs]
    known = sum((v.get("usage") or {}).get("totalTokens") is not None for v in msgs)
    return dict(
        scope="session",
        native=usage,
        legacy=old_usage if old else None,
        delta=tokens - hist if tokens is not None and hist is not None else None,
        differences=diffs,
        steps=len(ends),
        usage_steps=known,
        usage_coverage=ratio(known, len(ends)),
        call_count=len(calls),
        paired=t["quality"]["paired"],
        failed_tools=sum(c["status"] == "error" for c in calls),
        legacy_seconds=elapsed,
        wall_ms=wall,
        turn_union_ms=active,
        between_turns_ms=wall - active
        if wall is not None and active is not None
        else None,
        tool_sum_ms=sum(b - a for a, b in tools) if tools else None,
        tool_union_ms=span(tools),
        tool_time_coverage=ratio(len(tools), len(calls)),
        messages=len(msgs),
        attempt_records=len(of("assistant/attempt")),
        retry_started=len(of("llm/retry-started")),
        observed_model_events=len(msgs) + len(of("assistant/attempt")),
        observed_request_attempts=len(msgs) + len(of("assistant/attempt")),
        provider_requests=None,
        request_ms=None,
        step_to_message_union_ms=span(proxies),
        request_time_coverage=0 if msgs else None,
        stream_union_ms=span(streams),
        stream_coverage=ratio(
            sum(a is not None and b is not None for a, b in streams), len(msgs)
        ),
        stream_observation_ms=[
            dict(ref=x["id"], ms=x["time_ms"] - x["first_chunk_ms"])
            for x in msgs
            if x["first_chunk_ms"] is not None
            and x["time_ms"] is not None
            and x["time_ms"] >= x["first_chunk_ms"]
        ],
        billed_cost=None,
        scope_note="Reported usage, no billing data. Stream spans start at first chunk. Attempts are not provider request IDs.",
    )
