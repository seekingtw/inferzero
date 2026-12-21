#!/usr/bin/env python3
"""Quick tuning probe against an inferzero server.

Runs a fixed subset of standard-v1 fixtures:
  warmup (128) -> short (512) -> prompt-4k (128) -> prompt-16k (128)
Prints per-request timings and writes a small JSON summary.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import standard_v1_inferzero as s

STEPS = [
    ("warmup", "warmup", 128),
    ("performance-short-r1", "short", 512),
    ("performance-prompt-4k-r1", "prompt-4k", 128),
    ("performance-prompt-16k-r1", "prompt-16k", 128),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8090")
    ap.add_argument("--model", default="qwen4-35b-a3b-ud-q3-k-xl")
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--fixtures", default=s.default_fixtures_dir(),
                    help="Strata standard-v1 bundle directory")
    args = ap.parse_args()

    rows = []
    t_all = time.monotonic()
    for rid, case, maxout in STEPS:
        fx = json.load(open(os.path.join(args.fixtures, "requests", rid + ".json"), encoding="utf-8"))
        payload = s.make_payload(fx, args.model)
        payload["max_tokens"] = maxout
        rec = s.run_request(args.url, payload, args.timeout)
        tim = rec["timings"] or {}
        usage = rec["usage"] or {}
        pn = tim.get("prompt_n")
        pms = tim.get("prompt_ms")
        gn = tim.get("predicted_n")
        gms = tim.get("predicted_ms")
        pp = (pn / (pms / 1000.0)) if pn and pms else None
        tg = (gn / (gms / 1000.0)) if gn and gms else None
        row = {
            "id": rid, "case": case, "max_tokens": maxout,
            "status": "ok" if rec["error"] is None else "failed",
            "error": rec["error"],
            "input_tokens": usage.get("prompt_tokens"),
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "prompt_n": pn, "prompt_ms": pms, "prompt_tps": pp,
            "predicted_n": gn, "predicted_ms": gms, "decode_tps": tg,
            "draft_n": tim.get("draft_n"), "draft_accepted": tim.get("draft_n_accepted"),
            "ttft_s": rec["first_delta_s"], "total_s": rec["total_s"],
        }
        rows.append(row)
        print("  {case:10} {status:5} in={input_tokens} out={output_tokens} "
              "pp={pp} tg={tg} draft={a}/{d} total={tot}s{err}".format(
                  case=case, status=row["status"], input_tokens=row["input_tokens"],
                  output_tokens=row["output_tokens"],
                  pp=("%.1f" % pp) if pp else "-", tg=("%.2f" % tg) if tg else "-",
                  a=row["draft_accepted"], d=row["draft_n"],
                  tot=("%.1f" % rec["total_s"]) if rec["total_s"] else "-",
                  err=(" ERR=" + str(rec["error"])) if rec["error"] else ""), flush=True)
    elapsed = time.monotonic() - t_all
    out = {"tag": args.tag, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "elapsed_s": elapsed,
           "rows": rows}
    print("  elapsed %.1f s" % elapsed)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
