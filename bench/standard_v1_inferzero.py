#!/usr/bin/env python3
"""Run the frozen Strata standard-v1 benchmark fixtures against inferzero's
OpenAI-compatible server and write a Strata-standard-benchmark result folder.

The 22 required fixtures (1 warm-up, 9 performance, 12 sanity) are read from
Strata's bundle (terminal/bench/prompts/standard-v1).  Sampling/settings are
those the protocol specifies.  Optional concurrency stage is not run here.

The fixture bundle is not vendored in this repository: pass --fixtures DIR (or
set INFERZERO_STANDARD_V1_FIXTURES), pointing at the directory that contains
build.json and requests/*.json.  The output uses the Strata
strata-standard-benchmark schema v1 so it can be compared directly with a
Strata run.

Examples:
  python bench/standard_v1_quick.py            # fast tuning probe (4 requests)
  python bench/standard_v1_inferzero.py --out out/standard-v1 --fixtures <dir>
"""
import argparse
import copy
import datetime as dt
import hashlib
import http.client
import json
import math
import os
import statistics
import subprocess
import sys
import time
import urllib.parse

ASCII_WS = " \t\r\n\f\v"

PERF_CASES = ["short", "prompt-4k", "prompt-16k"]
METRICS = [
    ("prompt_tps", "tokens/s"),
    ("decode_tps", "tokens/s"),
    ("ttft_s", "s"),
    ("first_answer_s", "s"),
    ("total_s", "s"),
]
TARGET_TOKENS = {"prompt-4k": 4096, "prompt-16k": 16384}
JSON_WS = " \t\r\n"


class DuplicateKey(ValueError):
    pass


def _no_dup_pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise DuplicateKey(f"duplicate key {k!r}")
        d[k] = v
    return d


def strict_json_loads(s):
    return json.loads(s, object_pairs_hook=_no_dup_pairs,
                      parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"invalid constant {c}")))


def strict_equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if set(a.keys()) != set(b.keys()):
            return False
        return all(strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_utc():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_payload(fx, model):
    body = {
        "model": model,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": fx["max_output_tokens"],
        "seed": fx["seed"],
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.0,
        "presence_penalty": 0.0,
        "repetition_penalty": 1.0,
        "reasoning_effort": "xhigh",
        "reasoning_budget_tokens": 0,
        "chat_template_kwargs": {"enable_thinking": True, "preserve_thinking": True},
        "messages": fx["messages"],
    }
    if fx.get("tools") is not None:
        body["tools"] = fx["tools"]
    if fx.get("tool_choice") is not None:
        body["tool_choice"] = fx["tool_choice"]
    return body


def run_request(base, payload, timeout):
    """POST a streaming chat completion. Returns dict with raw measurements."""
    u = urllib.parse.urlparse(base)
    path = (u.path.rstrip("/") or "") + "/v1/chat/completions"
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    raw = json.dumps(payload).encode("utf-8")
    t0 = time.monotonic()
    rec = {
        "http_status": None,
        "error": None,
        "error_kind": None,
        "first_delta_s": None,
        "first_delta_kind": None,
        "first_reasoning_s": None,
        "first_answer_s": None,
        "finish_s": None,
        "total_s": None,
        "delta_events": 0,
        "finish_reason": None,
        "usage": None,
        "timings": None,
        "answer_parts": [],
        "reasoning_parts": [],
        "tool_calls": {},
        "sse_done": False,
    }
    try:
        conn.request("POST", path, body=raw, headers={
            "Content-Type": "application/json", "Accept": "text/event-stream"})
        resp = conn.getresponse()
        rec["http_status"] = resp.status
        if resp.status != 200:
            body = resp.read(4000).decode("utf-8", "replace")
            rec["error_kind"] = "http_%d" % resp.status
            rec["error"] = f"HTTP {resp.status}: {body[:1500]}"
            rec["total_s"] = time.monotonic() - t0
            return rec
        while True:
            line = resp.readline()
            if not line:
                break
            now = time.monotonic() - t0
            s = line.decode("utf-8", "replace").strip()
            if not s or s.startswith(":"):
                continue
            if not s.startswith("data:"):
                continue
            data = s[5:].strip()
            if data == "[DONE]":
                rec["sse_done"] = True
                continue
            try:
                obj = json.loads(data)
            except Exception as e:
                rec["error_kind"] = "malformed_stream"
                rec["error"] = f"bad JSON event: {e}"
                break
            if isinstance(obj.get("usage"), dict):
                rec["usage"] = obj["usage"]
            if isinstance(obj.get("timings"), dict):
                rec["timings"] = obj["timings"]
            if obj.get("error") is not None and not obj.get("choices"):
                rec["error_kind"] = "stream_error"
                rec["error"] = str(obj["error"])[:1500]
                break
            choices = obj.get("choices") or []
            if not choices:
                continue
            c = choices[0]
            d = c.get("delta") or {}
            r = d.get("reasoning_content") or d.get("reasoning") or ""
            t = d.get("content") or ""
            tcs = d.get("tool_calls") or []
            if isinstance(r, str) and r:
                rec["reasoning_parts"].append(r)
                if rec["first_reasoning_s"] is None:
                    rec["first_reasoning_s"] = now
                if rec["first_delta_kind"] is None:
                    rec["first_delta_kind"] = "reasoning"
                    rec["first_delta_s"] = now
                rec["delta_events"] += 1
            if isinstance(t, str) and t:
                rec["answer_parts"].append(t)
                if rec["first_answer_s"] is None:
                    rec["first_answer_s"] = now
                if rec["first_delta_kind"] is None:
                    rec["first_delta_kind"] = "answer"
                    rec["first_delta_s"] = now
                rec["delta_events"] += 1
            if tcs:
                for tc in tcs:
                    idx = tc.get("index", 0)
                    cur = rec["tool_calls"].setdefault(idx, {"id": None, "name": "", "arguments": ""})
                    if tc.get("id"):
                        cur["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        cur["name"] += fn["name"]
                    if fn.get("arguments"):
                        cur["arguments"] += fn["arguments"]
                if rec["first_answer_s"] is None:
                    rec["first_answer_s"] = now
                if rec["first_delta_kind"] is None:
                    rec["first_delta_kind"] = "tool_call"
                    rec["first_delta_s"] = now
                rec["delta_events"] += 1
            fr = c.get("finish_reason")
            if fr:
                rec["finish_reason"] = fr
                if rec["finish_s"] is None:
                    rec["finish_s"] = now
        rec["total_s"] = time.monotonic() - t0
        if rec["error"] is None:
            if not rec["sse_done"]:
                rec["error_kind"] = "stream_cut"
                rec["error"] = "stream ended without [DONE]"
            elif rec["finish_reason"] is None:
                rec["error_kind"] = "stream_cut"
                rec["error"] = "stream ended without finish_reason"
    except Exception as e:  # timeout, connection reset, ...
        rec["error_kind"] = rec["error_kind"] or "client_error"
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["total_s"] = time.monotonic() - t0
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return rec


def evaluate_sanity(fx, rec, answer, calls):
    exp = fx.get("expected") or {}
    cat = fx.get("category")
    if rec["error"] is not None:
        return {"category": cat, "passed": False, "reason": f"request failed: {rec['error'][:300]}"}
    if rec["finish_reason"] not in ("stop", "tool_calls"):
        return {"category": cat, "passed": False,
                "reason": f"request ended with finish_reason={rec['finish_reason']!r}"}
    kind = exp.get("kind")
    try:
        if kind == "text":
            got = answer.strip(ASCII_WS)
            want = exp["value"]
            if got == want:
                return {"category": cat, "passed": True, "reason": "the expected text"}
            return {"category": cat, "passed": False,
                    "reason": f"expected {want!r}, got {got[:200]!r}"}
        if kind == "json":
            got = answer.strip(ASCII_WS)
            try:
                parsed = strict_json_loads(got)
            except Exception as e:
                return {"category": cat, "passed": False,
                        "reason": f"answer is not one valid JSON value: {e}; answer={got[:160]!r}"}
            if strict_equal(parsed, exp["value"]):
                return {"category": cat, "passed": True, "reason": "the expected JSON value"}
            return {"category": cat, "passed": False,
                    "reason": f"expected {json.dumps(exp['value'])}, got {got[:200]!r}"}
        if kind == "tool_call":
            if len(calls) != 1:
                return {"category": cat, "passed": False,
                        "reason": f"expected exactly one structured tool call, got {len(calls)}"
                                  + ("" if calls else f"; answer={answer.strip(ASCII_WS)[:160]!r}")}
            c = calls[0]
            if c["name"] != exp["name"]:
                return {"category": cat, "passed": False,
                        "reason": f"expected tool {exp['name']!r}, got {c['name']!r}"}
            try:
                args = strict_json_loads(c["arguments"].strip(ASCII_WS) or "null")
            except Exception as e:
                return {"category": cat, "passed": False,
                        "reason": f"tool arguments are not valid JSON: {e}"}
            if strict_equal(args, exp["arguments"]):
                return {"category": cat, "passed": True, "reason": "the expected tool call"}
            return {"category": cat, "passed": False,
                    "reason": f"expected arguments {json.dumps(exp['arguments'])}, got {c['arguments'][:200]!r}"}
        return {"category": cat, "passed": False, "reason": f"unknown expected kind {kind!r}"}
    except Exception as e:
        return {"category": cat, "passed": False, "reason": f"evaluation error: {e}"}


def summarize(requests, phase, cases):
    out = []
    for case in cases:
        rel = [r for r in requests if r["phase"] == phase and r["case_id"] == case]
        for metric, unit in METRICS:
            vals, inc, exc = [], [], []
            for r in rel:
                rid = r["id"]
                if r["status"] not in ("completed", "truncated"):
                    exc.append({"request_id": rid, "reason": f"request status is {r['status']}"})
                    continue
                if metric in ("prompt_tps", "decode_tps"):
                    v = r["metrics"].get(metric)
                else:
                    v = r["timings"].get(metric)
                if v is None:
                    exc.append({"request_id": rid, "reason": f"{metric} is not available for this request"})
                    continue
                if not isinstance(v, (int, float)) or not math.isfinite(v):
                    exc.append({"request_id": rid, "reason": f"{metric} is not a finite number"})
                    continue
                vals.append(float(v))
                inc.append(rid)
            if vals:
                med = statistics.median(vals)
                mn, mx = min(vals), max(vals)
            else:
                med = mn = mx = None
            out.append({
                "phase": phase, "case_id": case, "concurrency": 1, "metric": metric, "unit": unit,
                "median": med, "min": mn, "max": mx, "n": len(vals),
                "included_request_ids": inc, "excluded": exc,
            })
    return out


def add_null_reasons(obj, missing, path=""):
    """Every null gets a JSON Pointer reason (generic if not already provided)."""
    if obj is None:
        if path and path not in missing:
            missing[path] = "not available (null) in this run"
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            esc = str(k).replace("~", "~0").replace("/", "~1")
            add_null_reasons(v, missing, f"{path}/{esc}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            add_null_reasons(v, missing, f"{path}/{i}")


def default_fixtures_dir():
    """Locate Strata's standard-v1 bundle without hardcoding one machine."""
    env = os.environ.get("INFERZERO_STANDARD_V1_FIXTURES")
    if env and os.path.isdir(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(here)
    candidates = []
    for base in (os.path.dirname(repo), os.path.dirname(os.path.dirname(repo))):
        for rel in (
            "strata/Strata-main/terminal/bench/prompts/standard-v1",
            "Strata-main/terminal/bench/prompts/standard-v1",
            "strata/Strata/terminal/bench/prompts/standard-v1",
            "Strata/terminal/bench/prompts/standard-v1",
            "strata/terminal/bench/prompts/standard-v1",
        ):
            candidates.append(os.path.join(base, *rel.split("/")))
    for c in candidates:
        if os.path.isfile(os.path.join(c, "build.json")):
            return c
    return candidates[0]


def detect_hardware():
    """Return (hardware_dict, software_dict_fields) for the current host.

    Best effort: on Windows asks CIM for CPU / RAM / GPU / OS; elsewhere falls
    back to platform values.  Fields that cannot be read are left null/empty
    so the schema's 'missing' list stays truthful.
    """
    gpus = []
    cpu = None
    ram = None
    os_name = "Windows" if os.name == "nt" else None
    os_ver = None
    driver = None
    if os.name == "nt":
        ps = (
            "$ErrorActionPreference='SilentlyContinue';"
            "$c=Get-CimInstance Win32_Processor|Select-Object -First 1;"
            "$m=Get-CimInstance Win32_ComputerSystem|Select-Object -First 1;"
            "$o=Get-CimInstance Win32_OperatingSystem|Select-Object -First 1;"
            "$g=@(Get-CimInstance Win32_VideoController|ForEach-Object {"
            "[pscustomobject]@{name=$_.Name;driver=$_.DriverVersion}});"
            "[pscustomobject]@{cpu=$c.Name;ram=$m.TotalPhysicalMemory;"
            "os=$o.Caption;version=$o.Version;gpus=$g}|ConvertTo-Json -Depth 4 -Compress"
        )
        try:
            raw = subprocess.check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                timeout=20, stderr=subprocess.DEVNULL,
            )
            info = json.loads(raw.decode("utf-8", "replace"))
            cpu = (info.get("cpu") or "").strip() or None
            try:
                ram = int(info.get("ram")) if info.get("ram") else None
            except (TypeError, ValueError):
                ram = None
            if info.get("version"):
                os_ver = str(info["version"])
            for i, g in enumerate(info.get("gpus") or []):
                name = (g.get("name") or "").strip()
                if not name or "Microsoft Basic" in name or "Remote Display" in name:
                    continue
                is_shared = not any(k in name for k in ("Arc(TM) Pro", "Arc Pro", "B580", "B570", "B60", "B65", "B70",
                                                        "A770", "A750", "A580", "A380", "Data Center"))
                gpus.append({
                    "device_index": len(gpus), "name": name,
                    "memory_bytes": None, "memory_kind": "shared" if is_shared else "dedicated",
                    "power_limit_w": None,
                })
                if driver is None and g.get("driver"):
                    driver = str(g["driver"])
        except Exception:
            pass
    if not cpu:
        cpu = os.environ.get("PROCESSOR_IDENTIFIER") or None
    drv = [{"name": "Intel Graphics Driver", "version": driver}] if driver else []
    hw = {
        "gpus": gpus, "cpu": cpu, "ram_bytes": ram,
        "storage": None, "background_workloads": [],
    }
    sw = {"os": {"name": os_name, "version": os_ver}, "drivers": drv}
    return hw, sw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8090")
    ap.add_argument("--model", default="qwen4-35b-a3b-ud-q3-k-xl")
    ap.add_argument("--fixtures", default=default_fixtures_dir(),
                    help="Strata standard-v1 bundle directory (contains build.json and requests/)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="inferzero")
    ap.add_argument("--variant", default="fast-mtp")
    ap.add_argument("--server-command", default="")
    ap.add_argument("--engine-log", default="")
    ap.add_argument("--config-summary", default="")  # JSON file or string describing launch/config
    ap.add_argument("--chat-template", default=os.environ.get("INFERZERO_STANDARD_V1_CHAT_TEMPLATE", ""),
                    help="chat_template.jinja to copy into provenance/ (optional)")
    ap.add_argument("--engine-version", default=os.environ.get("INFERZERO_VERSION", "inferzero"))
    ap.add_argument("--protocol-commit", default="4f07a6b1821ddb9f367ed113d68341d7761b1ceb",
                    help="Strata commit that produced the fixture bundle")
    ap.add_argument("--corpus-sha256", default="e75eff8b9feea04f745520b392c4c17d97aefc1ba185e222aa6740efa8f68407")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--only-performance", action="store_true", help="debug: skip sanity")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    fxdir = os.path.join(args.fixtures, "requests")
    if not os.path.isfile(os.path.join(args.fixtures, "build.json")) or not os.path.isdir(fxdir):
        ap.error("--fixtures must point at Strata's standard-v1 bundle (build.json + requests/); got %r" % args.fixtures)
    build = json.load(open(os.path.join(args.fixtures, "build.json"), encoding="utf-8"))
    meta = {r["id"]: r for r in build["requests"]}
    order = [r["id"] for r in build["requests"] if not r["id"].startswith("concurrency-")]

    os.makedirs(args.out, exist_ok=True)
    prov_dir = os.path.join(args.out, "provenance")
    os.makedirs(prov_dir, exist_ok=True)
    # copy protocol provenance from the Strata fixture bundle if present
    for fn in ("MANIFEST.sha256",):
        src = os.path.join(args.fixtures, fn)
        if os.path.exists(src):
            with open(src, "rb") as fi, open(os.path.join(prov_dir, "corpus-manifest.sha256"), "wb") as fo:
                fo.write(fi.read())
    src_build = os.path.join(args.fixtures, "build.json")
    if os.path.exists(src_build):
        with open(src_build, "rb") as fi, open(os.path.join(prov_dir, "corpus-build.json"), "wb") as fo:
            fo.write(fi.read())
    # chat template used for the frozen counts (optional provenance copy)
    template_candidates = []
    if args.chat_template:
        template_candidates.append(args.chat_template)
    template_candidates += [
        os.path.join(args.fixtures, "chat_template.jinja"),
        os.path.join(args.fixtures, "provenance", "chat_template.jinja"),
    ]
    for cand in template_candidates:
        if os.path.isfile(cand):
            with open(cand, "rb") as fi, open(os.path.join(prov_dir, "chat_template.jinja"), "wb") as fo:
                fo.write(fi.read())
            break

    requests_out = []
    outputs = []
    flags_nonconforming = []
    server_died = False

    # check server is alive
    def health_once():
        try:
            u = urllib.parse.urlparse(base)
            c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
            c.request("GET", (u.path.rstrip("/") or "") + "/health")
            r = c.getresponse()
            ok = r.status == 200
            r.read()
            c.close()
            return ok
        except Exception:
            return False

    started_at = now_utc()
    t_warm_dispatch = None
    t_last_end = None

    for rid in order:
        fx = json.load(open(os.path.join(fxdir, rid + ".json"), encoding="utf-8"))
        assert fx["id"] == rid, (fx["id"], rid)
        phase, case_id = fx["phase"], fx["case_id"]
        payload = make_payload(fx, args.model)
        req_rec = {
            "id": rid, "phase": phase, "case_id": case_id, "repetition": fx["repetition"],
            "seed": fx["seed"], "max_output_tokens": fx["max_output_tokens"],
            "concurrency": fx.get("concurrency", 1), "round": fx.get("round"),
            "status": "skipped", "finish_reason": None, "error": None,
            "tokens": {"input_tokens": None, "cached_tokens": None, "read_tokens": None,
                       "output_tokens": None, "decode_tokens": None},
            "timings": {"prompt_s": None, "decode_s": None, "ttft_s": None,
                        "first_answer_s": None, "total_s": None},
            "metrics": {"prompt_tps": None, "decode_tps": None},
            "sources": {k: None for k in ("input_tokens", "cached_tokens", "read_tokens",
                                            "output_tokens", "decode_tokens", "engine_timings",
                                            "client_timings")},
            "first_delta_kind": None,
            "token_accounting_note": None,
            "evaluation": None,
        }
        if server_died:
            req_rec["error"] = {"kind": "skipped", "message": "server unavailable after an earlier failure"}
            requests_out.append(req_rec)
            outputs.append({"request_id": rid, "skipped": True, "reason": req_rec["error"]["message"]})
            continue
        if rid == "warmup":
            t_warm_dispatch = time.monotonic()
        if args.only_performance and phase == "sanity":
            req_rec["error"] = {"kind": "skipped", "message": "debug run: sanity stage skipped"}
            requests_out.append(req_rec)
            continue
        print(f"[{now_utc()}] {rid} ...", flush=True)
        rec = run_request(base, payload, args.timeout)
        t_last_end = time.monotonic()
        status, finish = "failed", rec["finish_reason"]
        if rec["error"] is None:
            if finish == "length":
                status = "truncated"
            elif finish in ("stop", "tool_calls"):
                status = "completed"
            else:
                status = "failed"
                rec["error"] = f"unexpected finish_reason {finish!r}"
                rec["error_kind"] = "unexpected_finish"
        req_rec["status"] = status
        req_rec["finish_reason"] = finish
        if rec["error"] is not None:
            req_rec["error"] = {"kind": rec["error_kind"] or "error", "message": rec["error"]}

        answer = "".join(rec["answer_parts"])
        reasoning = "".join(rec["reasoning_parts"])
        calls = [rec["tool_calls"][k] for k in sorted(rec["tool_calls"], key=lambda x: str(x))]

        usage = rec["usage"] or {}
        tim = rec["timings"] or {}
        tok = req_rec["tokens"]
        if usage:
            tok["input_tokens"] = usage.get("prompt_tokens")
            ptd = usage.get("prompt_tokens_details") or {}
            tok["cached_tokens"] = ptd.get("cached_tokens")
            tok["output_tokens"] = usage.get("completion_tokens")
            req_rec["sources"]["input_tokens"] = "usage.prompt_tokens of the final stream chunk"
            req_rec["sources"]["cached_tokens"] = "usage.prompt_tokens_details.cached_tokens"
            req_rec["sources"]["output_tokens"] = "usage.completion_tokens of the final stream chunk"
        if tim:
            pn = tim.get("prompt_n")
            if isinstance(pn, (int, float)) and not isinstance(pn, bool):
                tok["read_tokens"] = int(pn)
                req_rec["sources"]["read_tokens"] = "timings.prompt_n"
            pms = tim.get("prompt_ms")
            if isinstance(pms, (int, float)) and not isinstance(pms, bool):
                req_rec["timings"]["prompt_s"] = pms / 1000.0
            pn2 = tim.get("predicted_n")
            pms2 = tim.get("predicted_ms")
            rate = tim.get("predicted_per_second")
            decode_s = (pms2 / 1000.0) if isinstance(pms2, (int, float)) and not isinstance(pms2, bool) else None
            if decode_s is not None:
                req_rec["timings"]["decode_s"] = decode_s
            if isinstance(pn2, (int, float)) and not isinstance(pn2, bool):
                ok = True
                if isinstance(rate, (int, float)) and decode_s is not None:
                    expect = rate * decode_s
                    ok = abs(pn2 - expect) <= 0.05 * decode_s + 1.0
                if ok:
                    tok["decode_tokens"] = int(pn2)
                    req_rec["sources"]["decode_tokens"] = "timings.predicted_n (agrees with timings.predicted_per_second x predicted_ms)"
                elif isinstance(rate, (int, float)) and decode_s is not None:
                    tok["decode_tokens"] = int(round(rate * decode_s))
                    req_rec["sources"]["decode_tokens"] = "derived from timings.predicted_per_second x timings.predicted_ms / 1000"
                    req_rec["token_accounting_note"] = (
                        f"predicted_n={pn2} disagrees with predicted_per_second x predicted_ms; used the rate's implied count")
            req_rec["sources"]["engine_timings"] = (
                "timings.prompt_ms, timings.predicted_ms, timings.predicted_per_second of the final stream chunk (raw values in outputs.jsonl)")
        # client timings
        if rec["first_delta_s"] is not None:
            req_rec["timings"]["ttft_s"] = rec["first_delta_s"]
            req_rec["first_delta_kind"] = rec["first_delta_kind"]
            req_rec["sources"]["client_timings"] = "client monotonic clock from dispatch; event offsets in outputs.jsonl"
        if rec["first_answer_s"] is not None:
            req_rec["timings"]["first_answer_s"] = rec["first_answer_s"]
        if rec["total_s"] is not None:
            req_rec["timings"]["total_s"] = rec["total_s"]
        # rates
        if tok["read_tokens"] and req_rec["timings"]["prompt_s"] and req_rec["timings"]["prompt_s"] > 0:
            req_rec["metrics"]["prompt_tps"] = tok["read_tokens"] / req_rec["timings"]["prompt_s"]
        if tok["decode_tokens"] and req_rec["timings"]["decode_s"] and req_rec["timings"]["decode_s"] > 0:
            req_rec["metrics"]["decode_tps"] = tok["decode_tokens"] / req_rec["timings"]["decode_s"]
        # evaluation
        if phase == "sanity":
            req_rec["evaluation"] = evaluate_sanity(fx, rec, answer, calls)
        # protocol conformance checks
        it = tok["input_tokens"]
        if case_id in TARGET_TOKENS and isinstance(it, (int, float)):
            tgt = TARGET_TOKENS[case_id]
            if abs(it - tgt) / tgt > 0.02:
                flags_nonconforming.append(f"{rid}: input_tokens {it} outside 2% of {tgt}")
        msp = meta.get(rid, {}).get("max_shared_prefix_tokens")
        ct = tok["cached_tokens"]
        if isinstance(ct, (int, float)) and isinstance(msp, (int, float)) and ct > msp + 8:
            flags_nonconforming.append(f"{rid}: cached_tokens {ct} exceeds max_shared_prefix_tokens {msp}+8")
        if rec["http_status"] in (400, 422):
            flags_nonconforming.append(f"{rid}: server refused the request settings with HTTP {rec['http_status']}")
        # row summary for console
        pt = req_rec["metrics"]["prompt_tps"]
        dt_ = req_rec["metrics"]["decode_tps"]
        print(f"    -> {status} finish={finish} in={it} cached={ct} read={tok['read_tokens']} out={tok['output_tokens']} "
              f"prompt={req_rec['timings']['prompt_s'] and round(req_rec['timings']['prompt_s'],2)}s "
              f"decode={req_rec['timings']['decode_s'] and round(req_rec['timings']['decode_s'],2)}s "
              f"pp={pt and round(pt,1)} tg={dt_ and round(dt_,1)}"
              + (f" eval={req_rec['evaluation']['passed']} ({req_rec['evaluation']['reason'][:80]})"
                 if req_rec["evaluation"] else ""), flush=True)
        requests_out.append(req_rec)
        outputs.append({
            "request_id": rid, "phase": phase, "case_id": case_id, "request": payload,
            "final_answer": answer, "reasoning": reasoning, "tool_calls": calls,
            "finish_reason": finish, "usage": rec["usage"], "timings": rec["timings"],
            "client": {"dispatch": 0.0, "first_delta_s": rec["first_delta_s"],
                       "first_delta_kind": rec["first_delta_kind"],
                       "first_reasoning_s": rec["first_reasoning_s"],
                       "first_answer_s": rec["first_answer_s"],
                       "finish_s": rec["finish_s"], "total_s": rec["total_s"]},
            "status": status, "error": req_rec["error"],
        })
        # warm-up failure skips everything after it (protocol)
        if rid == "warmup" and status == "failed":
            server_died = True
            flags_nonconforming.append("warm-up failed; subsequent requests were skipped")
        elif status == "failed" and rec["http_status"] is None and not health_once():
            server_died = True

    # counts
    def count(phase):
        rs = [r for r in requests_out if r["phase"] == phase]
        return {
            "planned": len(rs),
            "attempted": sum(1 for r in rs if r["status"] in ("completed", "truncated", "failed")),
            "completed": sum(1 for r in rs if r["status"] == "completed"),
            "truncated": sum(1 for r in rs if r["status"] == "truncated"),
            "failed": sum(1 for r in rs if r["status"] == "failed"),
            "skipped": sum(1 for r in rs if r["status"] == "skipped"),
        }

    counts = {"warmup": count("warmup"), "performance": count("performance"),
              "sanity": count("sanity"), "concurrency": {"planned": 0, "attempted": 0, "completed": 0,
                                                          "truncated": 0, "failed": 0, "skipped": 0}}
    summaries = summarize(requests_out, "performance", PERF_CASES)

    # quality
    cats = {"instruction": {"passed": 0, "total": 4}, "retrieval": {"passed": 0, "total": 4},
            "tool_call": {"passed": 0, "total": 4}}
    for r in requests_out:
        if r["phase"] == "sanity":
            ev = r["evaluation"] or {}
            c = ev.get("category")
            if c in cats and ev.get("passed"):
                cats[c]["passed"] += 1
    quality = {"passed": sum(c["passed"] for c in cats.values()), "total": 12, "categories": cats}

    status = "complete"
    if any(r["status"] == "skipped" and not (args.only_performance and r["phase"] == "sanity") for r in requests_out):
        status = "partial"
    if flags_nonconforming:
        status = "nonconforming"

    # config
    cfg = {}
    if args.config_summary:
        try:
            if os.path.exists(args.config_summary):
                cfg = json.load(open(args.config_summary, encoding="utf-8"))
            else:
                cfg = json.loads(args.config_summary)
        except Exception as e:
            cfg = {"raw": args.config_summary, "parse_error": str(e)}
    context_tokens = cfg.get("context_tokens", 131072)
    variant_tag = args.variant
    config = {
        "track": "custom",
        "track_notes": f"inferzero {args.engine_version}; variant {variant_tag}",
        "context_tokens": context_tokens,
        "server_capacity": 1,
        "kv_cache": cfg.get("kv_cache", {}),
        "expert_cache": cfg.get("expert_cache", {}),
        "offloading": cfg.get("offloading", {}),
        "prefill": cfg.get("prefill", {}),
        "mtp": cfg.get("mtp", {}),
        "calibration": cfg.get("calibration", {}),
        "experimental_options": cfg.get("experimental_options", {}),
        "template": {"path": "provenance/chat_template.jinja",
                     "sha256": sha256_file(os.path.join(prov_dir, "chat_template.jinja"))
                     if os.path.exists(os.path.join(prov_dir, "chat_template.jinja")) else None},
        "sampling": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0,
                     "presence_penalty": 0.0, "repetition_penalty": 1.0, "reasoning_effort": "xhigh"},
        "chat_template_kwargs": {"enable_thinking": True, "preserve_thinking": True},
    }
    with open(os.path.join(args.out, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"engine": "inferzero", "variant": variant_tag, "server_command": args.server_command,
                   "summary": cfg}, f, indent=2)
    # engine log copy
    log_dst = os.path.join(args.out, "engine.log")
    if args.engine_log and os.path.exists(args.engine_log):
        with open(args.engine_log, "rb") as fi, open(log_dst, "wb") as fo:
            fo.write(fi.read())
    else:
        open(log_dst, "wb").close()
    # outputs jsonl
    out_path = os.path.join(args.out, "outputs.jsonl")
    with open(out_path, "w", encoding="utf-8") as f:
        for o in outputs:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")

    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + hashlib.sha1(
        (variant_tag + now_utc()).encode()).hexdigest()[:8]
    duration = (t_last_end - t_warm_dispatch) if (t_last_end and t_warm_dispatch) else None
    run = {
        "id": run_id, "started_at": started_at, "status": status,
        "required_duration_s": round(duration, 3) if duration is not None else None,
        "optional_duration_s": None, "optional_concurrency": False,
        "command": args.server_command or f"python standard_v1_inferzero.py --url {base} --variant {variant_tag}",
    }
    hardware, sw_env = detect_hardware()
    software = {
        "os": sw_env["os"],
        "drivers": sw_env["drivers"],
        "runtime": None,
        "strata_commit": None,
        "engine_version": args.engine_version,
        "build_kind": "release",
        "runner_commit": None,
        "build_options": None,
    }
    model = {
        "id": "Qwen4-35B-A3B-UD-Q3_K_XL", "revision": None, "source_revision": None,
        "quantization": "UD-Q3_K_XL", "files": None, "tokenizer_revision": None, "custom_pack": None,
    }
    artifacts = []
    for kind, rel in (("outputs", "outputs.jsonl"), ("config", "config.json"), ("engine_log", "engine.log"),
                      ("provenance", "provenance/chat_template.jinja"),
                      ("provenance", "provenance/corpus-manifest.sha256"),
                      ("provenance", "provenance/corpus-build.json")):
        p = os.path.join(args.out, rel)
        if os.path.exists(p):
            artifacts.append({"kind": kind, "path": rel, "sha256": sha256_file(p)})

    missing = {
        "/protocol/model_card_revision": "the profile's model-card revision is not pinned yet (protocol draft)",
        "/run/optional_duration_s": "the optional concurrency stage was not selected",
        "/hardware/gpus/0/memory_bytes": "integrated GPU shares system RAM; no dedicated memory to report",
        "/hardware/gpus/0/power_limit_w": "no power limit available for this card from the local tools",
        "/hardware/storage": "the drive holding the model files was not probed",
        "/software/runtime": "inferzero runs on Intel OpenCL / Level Zero; no CUDA, ROCm or Metal runtime",
        "/software/strata_commit": "not a Strata build: the engine under test is inferzero",
        "/software/runner_commit": "protocol fixtures from Strata %s; runner is inferzero bench/standard_v1_inferzero.py" % args.protocol_commit,
        "/software/build_options": "inferzero release binary does not report build options",
        "/model/revision": "quantization repository revision not given",
        "/model/source_revision": "source revision not given",
        "/model/files": "model files were not hashed in this run (existing local files; skipped for time)",
        "/model/tokenizer_revision": "tokenizer revision not given",
        "/model/custom_pack": "no custom pack was built; existing local GGUF files were used",
    }
    results = {
        "format": "strata-standard-benchmark", "schema_version": 1,
        "protocol": {
            "id": build["protocol_id"], "git_commit": args.protocol_commit,
            "profile": build["profile"], "corpus_sha256": args.corpus_sha256,
            "model_card_revision": None,
        },
        "run": run, "hardware": hardware, "software": software, "model": model,
        "configuration": config, "request_counts": counts, "requests": requests_out,
        "summaries": summaries, "concurrency_rounds": [], "quality": quality,
        "artifacts": artifacts, "missing": missing,
        "extensions": {
            "suite": "standard-v1", "runner": "bench/standard_v1_inferzero.py (inferzero adaptation of the Strata standard-v1 protocol)",
            "engine": "inferzero", "variant": variant_tag,
            "status_reasons": flags_nonconforming, "optional_stage_skipped": True,
            "config_summary": cfg,
        },
    }
    add_null_reasons(results, missing)
    with open(os.path.join(args.out, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print("STATUS", status, "quality", f"{quality['passed']}/12", "duration_s", run["required_duration_s"])
    print("OUT", args.out)
    if flags_nonconforming:
        print("REASONS", flags_nonconforming)
    return 0


if __name__ == "__main__":
    sys.exit(main())
