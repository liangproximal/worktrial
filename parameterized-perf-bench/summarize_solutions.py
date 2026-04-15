#!/usr/bin/env python3
"""Generate 1-line LLM summaries of each solution.cpp via OpenRouter + haiku.
Caches to parameterized-tasks/summaries_cache.json keyed by SHA1(code).
"""
import json, os, hashlib, glob, sys, time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "parameterized-tasks" / "summaries_cache.json"
cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}

def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line.startswith("export "): line = line[7:]
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
load_env()
KEY = os.environ.get("OPENROUTER_API_KEY")
assert KEY, "OPENROUTER_API_KEY missing"

SYS = "You summarize C++ KV-store implementations in ONE terse sentence (<=20 words) describing the data structure and key optimizations. No preamble."

def summarize(code: str) -> str:
    h = hashlib.sha1(code.encode()).hexdigest()
    if h in cache:
        return cache[h]
    body = json.dumps({
        "model": "anthropic/claude-haiku-4.5",
        "messages": [{"role":"system","content":SYS},{"role":"user","content":code[:12000]}],
        "max_tokens": 80,
    }).encode()
    req = Request("https://openrouter.ai/api/v1/chat/completions",
                  data=body, headers={
                      "Authorization": f"Bearer {KEY}",
                      "Content-Type": "application/json",
                      "HTTP-Referer": "https://harbor.local",
                  })
    try:
        with urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
            out = data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        out = f"(summary error: {e})"
    cache[h] = out
    CACHE.write_text(json.dumps(cache, indent=1))
    return out

def collect():
    trials = []
    for job_dir in (ROOT / "jobs").iterdir():
        if not job_dir.is_dir(): continue
        for trial_dir in job_dir.iterdir():
            if not trial_dir.is_dir(): continue
            if not any(trial_dir.name.startswith(p) for p in ("kv-read-heavy","kv-hotkey","kv-churn","kv-rangescan","kv-sequential","kv-insert-heavy","kv-realtime","kv-weighted")):
                continue
            art = trial_dir / "artifacts"
            if not art.exists(): continue
            code = ""
            for f in sorted(art.iterdir()):
                if f.suffix in (".cpp",".h",".hpp") and f.name != "manifest.json":
                    try: code += f"// ─── {f.name} ───\n{f.read_text()}\n"
                    except (OSError, UnicodeDecodeError): pass
            if code.strip():
                trials.append((trial_dir.name, code))
    return trials

def main():
    trials = collect()
    print(f"found {len(trials)} trials", flush=True)
    for i, (name, code) in enumerate(trials):
        h = hashlib.sha1(code.encode()).hexdigest()
        if h in cache:
            continue
        print(f"[{i+1}/{len(trials)}] {name[:60]}... ", end="", flush=True)
        s = summarize(code)
        print(s[:100], flush=True)
    print(f"cache has {len(cache)} entries at {CACHE}")

if __name__ == "__main__":
    main()
