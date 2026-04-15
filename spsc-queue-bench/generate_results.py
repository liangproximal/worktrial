#!/usr/bin/env python3
"""Generate results.html dashboard for SPSC queue benchmark.

Usage: python3 generate_results.py [jobs_dir] [output_html]

Scans all job directories for spsc-queue trials and generates a dashboard.
"""
import json
import sys
import html as html_mod
import math
from pathlib import Path
from collections import defaultdict
from statistics import median, stdev
from datetime import datetime

JOBS_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "harbor" / "jobs"
OUTPUT = sys.argv[2] if len(sys.argv) > 2 else str(Path(__file__).resolve().parent / "results.html")


def parse_trial(trial_dir: Path) -> dict | None:
    result_file = trial_dir / "result.json"
    if not result_file.exists():
        return None
    try:
        r = json.loads(result_file.read_text())
    except Exception:
        return None

    reward = 0.0
    vr = r.get("verifier_result") or {}
    rewards = vr.get("rewards") or {}
    reward = rewards.get("reward", 0.0)
    reward_txt = trial_dir / "verifier" / "reward.txt"
    if reward == 0 and reward_txt.exists():
        try:
            reward = float(reward_txt.read_text().strip())
        except Exception:
            pass

    started = r.get("started_at", "")
    finished = r.get("finished_at", "")
    duration_sec = 0.0
    if started and finished:
        try:
            t0 = datetime.fromisoformat(started.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(finished.replace("Z", "+00:00"))
            duration_sec = (t1 - t0).total_seconds()
        except Exception:
            pass

    agent_info = r.get("agent_info") or {}
    model_info = agent_info.get("model_info") or {}
    model_name = model_info.get("name", "unknown")
    model_provider = model_info.get("provider", "")
    task_name = r.get("task_name", trial_dir.name)

    traj_file = trial_dir / "agent" / "trajectory.json"
    tokens_prompt = 0
    tokens_completion = 0
    cost_usd = 0.0
    n_steps = 0
    if traj_file.exists():
        try:
            traj = json.loads(traj_file.read_text())
            fm = traj.get("final_metrics") or {}
            tokens_prompt = fm.get("total_prompt_tokens", 0)
            tokens_completion = fm.get("total_completion_tokens", 0)
            cost_usd = fm.get("total_cost_usd", 0.0)
            n_steps = len(traj.get("steps") or [])
        except Exception:
            pass

    exc = r.get("exception_info")
    error = exc.get("exception_type", "") if exc else ""

    # Read solution files from artifacts
    solution_files = {}
    artifacts_dir = trial_dir / "artifacts"
    if artifacts_dir.exists():
        for f in sorted(artifacts_dir.iterdir()):
            if f.suffix in (".cpp", ".h", ".hpp") and f.name != "manifest.json":
                try:
                    solution_files[f.name] = f.read_text()
                except Exception:
                    pass

    return {
        "trial_id": trial_dir.name,
        "trial_path": str(trial_dir),
        "task": task_name,
        "model": model_name,
        "provider": model_provider,
        "reward": reward,
        "duration_sec": duration_sec,
        "tokens_prompt": tokens_prompt,
        "tokens_completion": tokens_completion,
        "tokens_total": tokens_prompt + tokens_completion,
        "cost_usd": cost_usd,
        "steps": n_steps,
        "error": error,
        "solution_files": solution_files,
    }


def main():
    all_trials = []
    for job_dir in sorted(JOBS_DIR.iterdir()):
        if not job_dir.is_dir():
            continue
        for trial_dir in sorted(job_dir.iterdir()):
            if not trial_dir.is_dir():
                continue
            if not trial_dir.name.startswith("spsc-queue"):
                continue
            if not (trial_dir / "result.json").exists():
                continue
            data = parse_trial(trial_dir)
            if data:
                data["job"] = job_dir.name
                all_trials.append(data)

    # Only keep openrouter models
    all_trials = [t for t in all_trials if "openrouter" in t["model"].lower() or "openrouter" in t["provider"].lower()]

    # Only keep runs from EC2 with -march=native unstripped oracle (cutoff: 2026-04-12__19-47)
    NATIVE_CUTOFF = "2026-04-12__19-47"
    all_trials = [t for t in all_trials if t["job"] >= NATIVE_CUTOFF]

    if not all_trials:
        print("No completed SPSC queue trials found.")
        sys.exit(1)

    # Group by model
    agg = defaultdict(list)
    for t in all_trials:
        agg[t["model"]].append(t)

    models = sorted(set(t["model"] for t in all_trials))

    # Per-model aggregates
    model_agg = {}
    for model, tt in agg.items():
        rewards = sorted([t["reward"] for t in tt])
        nonzero_rewards = [r for r in rewards if r > 0]
        best_trial = max(tt, key=lambda t: t["reward"])
        mean_r = sum(rewards) / len(rewards)
        std_r = stdev(rewards) if len(rewards) > 1 else 0.0
        cv = std_r / mean_r if mean_r > 0 else 0.0
        model_agg[model] = {
            "median": median(rewards),
            "best": max(rewards),
            "worst": min(rewards),
            "mean": mean_r,
            "std": std_r,
            "cv": cv,
            "n": len(rewards),
            "n_success": len(nonzero_rewards),
            "rewards": rewards,
            "total_cost": sum(t["cost_usd"] for t in tt),
            "avg_cost": sum(t["cost_usd"] for t in tt) / len(tt),
            "avg_duration": sum(t["duration_sec"] for t in tt) / len(tt),
            "avg_steps": sum(t["steps"] for t in tt) / len(tt),
            "avg_tokens": sum(t["tokens_total"] for t in tt) / len(tt),
            "best_trial": best_trial,
            "trials": sorted(tt, key=lambda t: -t["reward"]),
            "errors": sum(1 for t in tt if t["error"]),
        }

    html = render(all_trials, models, model_agg)
    Path(OUTPUT).write_text(html)
    print(f"Wrote {OUTPUT} ({len(all_trials)} trials, {len(models)} models)")


def rc(val):
    """Reward color: returns (bg, fg)."""
    if val is None: return "#1c2028", "#484f58"
    if val == 0: return "#3d1214", "#f85149"
    if val < 0.5: return "#3b2607", "#f0883e"
    if val < 0.8: return "#3b2607", "#f0883e"
    if val < 1.0: return "#1c2028", "#8b949e"
    if val < 1.1: return "#0c2d6b", "#58a6ff"
    if val < 2.0: return "#0d3117", "#3fb950"
    return "#3b2f04", "#f0e68c"


def render(trials, models, model_agg):
    sorted_models = sorted(models, key=lambda m: -model_agg[m]["median"])
    short = lambda m: m.split("/")[-1]

    total_cost = sum(t["cost_usd"] for t in trials)
    total_tokens = sum(t["tokens_total"] for t in trials)
    n_attempts = max(model_agg[m]["n"] for m in models) if models else 0

    # === LEADERBOARD TABLE ===
    rank_colors = ["#f0e68c", "#c0c0c0", "#cd7f32"] + ["#58a6ff"] * 5 + ["#8b949e"] * 20

    best_median = max((model_agg[m]["median"] for m in sorted_models), default=0)
    best_best = max((model_agg[m]["best"] for m in sorted_models), default=0)
    best_cost = min((model_agg[m]["total_cost"] for m in sorted_models), default=0)
    best_duration = min((model_agg[m]["avg_duration"] for m in sorted_models), default=0)
    best_steps = min((model_agg[m]["avg_steps"] for m in sorted_models), default=0)
    best_tokens = min((model_agg[m]["avg_tokens"] for m in sorted_models), default=0)

    lb_rows = ""
    for i, model in enumerate(sorted_models):
        s = model_agg[model]
        accent = rank_colors[min(i, len(rank_colors) - 1)]
        bg_med, fg_med = rc(s["median"])
        bg_best, fg_best = rc(s["best"])

        median_cls = ' lb-best' if s['median'] == best_median else ''
        best_cls = ' lb-best' if s['best'] == best_best else ''
        cost_cls = ' lb-best' if s['total_cost'] == best_cost else ''
        dur_cls = ' lb-best' if s['avg_duration'] == best_duration else ''
        steps_cls = ' lb-best' if s['avg_steps'] == best_steps else ''
        tokens_cls = ' lb-best' if s['avg_tokens'] == best_tokens else ''
        err_color = "color:var(--red)" if s['errors'] else "color:var(--green)"

        cv_pct = s["cv"] * 100
        cv_class = "cv-low" if cv_pct < 10 else "cv-mid" if cv_pct < 30 else "cv-high"

        lb_rows += f"""<tr class="lb-row">
            <td class="lb-rank" style="color:{accent}">#{i+1}</td>
            <td class="lb-model-cell"><span class="lb-model">{short(model)}</span><br><span class="lb-provider">{model}</span></td>
            <td class="num{median_cls}" style="background:{bg_med};color:{fg_med};border-radius:4px;font-weight:700">{s['median']:.3f}x</td>
            <td class="num{best_cls}" style="background:{bg_best};color:{fg_best};border-radius:4px;font-weight:700">{s['best']:.3f}x</td>
            <td class="num">{s['mean']:.3f}x</td>
            <td class="num {cv_class}">&plusmn;{s['std']:.3f} <span class="cv-label">({cv_pct:.0f}%CV)</span></td>
            <td class="num">{s['n_success']}/{s['n']}</td>
            <td class="num{cost_cls}">${s['total_cost']:.2f}</td>
            <td class="num{dur_cls}">{s['avg_duration']:.0f}s</td>
            <td class="num{steps_cls}">{s['avg_steps']:.0f}</td>
            <td class="num{tokens_cls}">{s['avg_tokens']:,.0f}</td>
            <td class="num" style="{err_color}">{s['errors']}</td>
        </tr>"""

    # === BAR CHART (median speedup per model) ===
    max_median = max((model_agg[m]["median"] for m in sorted_models), default=1)
    bar_rows = ""
    for i, model in enumerate(sorted_models):
        s = model_agg[model]
        accent = rank_colors[min(i, len(rank_colors) - 1)]
        pct = (s["median"] / max_median * 100) if max_median > 0 else 0
        bg, fg = rc(s["median"])
        bar_rows += f"""
        <div class="bar-row">
            <div class="bar-label">{short(model)}</div>
            <div class="bar-track">
                <div class="bar-fill" style="width:{pct:.1f}%;background:{fg}"></div>
                <span class="bar-value">{s['median']:.3f}x</span>
            </div>
        </div>"""

    # === DETAIL VIEW (per model, expandable with all trials + code) ===
    detail_rows = ""
    detail_idx = 0
    for model in sorted_models:
        s = model_agg[model]
        sm = short(model)
        bg, fg = rc(s["median"])

        cv_pct = s["cv"] * 100
        cv_class = "cv-low" if cv_pct < 10 else "cv-mid" if cv_pct < 30 else "cv-high"
        std_str = f"{s['std']:.3f}"

        # Build expandable section with all trials + code
        expand_id = f"expand-{detail_idx}"
        trials_detail = ""
        for ti, t in enumerate(s["trials"]):
            tbg, tfg = rc(t["reward"])
            code_parts = []
            for fname, content in t.get("solution_files", {}).items():
                code_parts.append(f"// ─── {fname} ───\n{content}")
            code_escaped = html_mod.escape("\n".join(code_parts)) if code_parts else ""
            code_id = f"code-{detail_idx}-{ti}"
            code_btn = f"""<button class="code-btn" onclick="event.stopPropagation();toggleCode('{code_id}')">View Code</button>""" if code_escaped else ""
            code_block = f"""<div class="trial-code-wrap" id="{code_id}" style="display:none">
                <pre class="code-block">{code_escaped}</pre></div>""" if code_escaped else ""

            err_badge = f'<span style="color:var(--red);font-size:11px;margin-left:8px">{html_mod.escape(t["error"][:40])}</span>' if t["error"] else ""

            trials_detail += f"""
            <div class="trial-detail-row">
                <div class="trial-detail-header">
                    <span class="trial-num">Trial {ti+1}</span>
                    <span class="trial-reward-big" style="background:{tbg};color:{tfg}">{t['reward']:.4f}x</span>
                    <span class="trial-meta">{t['duration_sec']:.0f}s &middot; {t['steps']} steps &middot; {t['tokens_total']:,} tokens &middot; ${t['cost_usd']:.3f}</span>
                    {err_badge}
                    <span class="trial-tid">{t['trial_id'][:35]}</span>
                    {code_btn}
                </div>
                {code_block}
            </div>"""

        expand_section = f"""<tr class="expand-row" id="{expand_id}" style="display:none">
            <td colspan="10">
                <div class="expand-container">{trials_detail}</div>
            </td></tr>"""

        detail_rows += f"""<tr class="detail-row clickable" onclick="toggleCode('{expand_id}')">
            <td>{sm}</td>
            <td style="background:{bg};color:{fg};font-weight:700;text-align:right;border-radius:4px">{s['median']:.3f}x</td>
            <td class="num">{s['mean']:.3f}x</td>
            <td class="num">{s['best']:.3f}x</td>
            <td class="num">{s['worst']:.3f}x</td>
            <td class="num {cv_class}">&plusmn;{std_str} <span class="cv-label">({cv_pct:.0f}%CV)</span></td>
            <td class="num">{s['n_success']}/{s['n']}</td>
            <td class="num">{s['avg_duration']:.0f}s</td>
            <td class="num">${s['total_cost']:.3f}</td>
            <td class="expand-indicator">&#x25BC;</td>
        </tr>{expand_section}"""
        detail_idx += 1

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>SPSC Queue — Agent Benchmark Results</title>
<style>
:root {{
    --bg-0: #0a0e14; --bg-1: #0d1117; --bg-2: #161b22; --bg-3: #21262d;
    --border: #30363d; --text-0: #f0f6fc; --text-1: #c9d1d9; --text-2: #8b949e; --text-3: #484f58;
    --blue: #58a6ff; --green: #3fb950; --red: #f85149; --orange: #f0883e; --yellow: #f0e68c;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
       background: var(--bg-0); color: var(--text-1); line-height: 1.5; }}
.container {{ max-width: 1400px; margin: 0 auto; padding: 32px 24px; }}

.header {{ margin-bottom: 40px; }}
.header h1 {{ font-size: 32px; color: var(--text-0); font-weight: 800; letter-spacing: -1px; }}
.header .subtitle {{ color: var(--text-2); font-size: 14px; margin-top: 4px; }}
.header .meta {{ color: var(--text-2); font-size: 14px; margin-top: 12px; display: flex; gap: 20px; flex-wrap: wrap; }}
.pill {{ background: var(--bg-2); padding: 2px 10px; border-radius: 12px; font-weight: 600; color: var(--text-1); }}

.tabs {{ display: flex; gap: 2px; margin-bottom: 32px; background: var(--bg-2); border-radius: 10px; padding: 4px; width: fit-content; }}
.tab {{ padding: 8px 20px; border-radius: 8px; cursor: pointer; color: var(--text-2); font-size: 14px; font-weight: 500; transition: all 0.15s; user-select: none; }}
.tab:hover {{ color: var(--text-1); background: var(--bg-3); }}
.tab.active {{ background: var(--blue); color: #fff; }}
.tab-content {{ display: none; }}
.tab-content.active {{ display: block; animation: fadeIn 0.2s ease; }}
@keyframes fadeIn {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}

/* Bar chart */
.bar-chart {{ max-width: 800px; }}
.bar-row {{ display: flex; align-items: center; margin-bottom: 8px; }}
.bar-label {{ width: 140px; font-size: 13px; font-weight: 600; color: var(--text-1); text-align: right; padding-right: 16px; white-space: nowrap; }}
.bar-track {{ flex: 1; background: var(--bg-2); border-radius: 6px; height: 32px; position: relative; overflow: visible; }}
.bar-fill {{ height: 100%; border-radius: 6px; transition: width 0.5s ease; min-width: 2px; }}
.bar-value {{ position: absolute; right: -60px; top: 50%; transform: translateY(-50%); font-size: 13px; font-weight: 700; color: var(--text-1); font-variant-numeric: tabular-nums; }}
.oracle-line {{ position: absolute; left: 0; top: -4px; bottom: -4px; width: 2px; background: var(--yellow); z-index: 10; }}
.oracle-label {{ position: absolute; top: -18px; font-size: 10px; color: var(--yellow); white-space: nowrap; }}

/* Leaderboard table */
.lb-table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
.lb-table thead th {{
    background: var(--bg-2); color: var(--text-2); padding: 12px 14px;
    font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;
    border-bottom: 2px solid var(--border); position: sticky; top: 0; z-index: 1;
    cursor: pointer; white-space: nowrap; text-align: right; user-select: none;
}}
.lb-table thead th:first-child {{ text-align: center; }}
.lb-table thead th:nth-child(2) {{ text-align: left; }}
.lb-table thead th:hover {{ color: var(--text-0); }}
.lb-table thead th::after {{ content: ' \\25B5'; opacity: 0.3; font-size: 9px; }}
.lb-table thead th.sort-asc::after {{ content: ' \\25B2'; opacity: 1; color: var(--blue); }}
.lb-table thead th.sort-desc::after {{ content: ' \\25BC'; opacity: 1; color: var(--blue); }}
.lb-table td {{ padding: 11px 14px; border-bottom: 1px solid var(--bg-3); vertical-align: middle; }}
.lb-row {{ transition: background 0.1s; }}
.lb-row:hover {{ background: var(--bg-2); }}
.lb-rank {{ font-size: 15px; font-weight: 800; text-align: center !important; min-width: 52px; font-variant-numeric: tabular-nums; }}
.lb-model-cell {{ text-align: left !important; min-width: 180px; }}
.lb-model {{ font-size: 14px; font-weight: 700; color: var(--text-0); }}
.lb-provider {{ font-size: 10px; color: var(--text-3); font-family: monospace; }}
.lb-table .num {{ text-align: right; font-variant-numeric: tabular-nums; color: var(--text-2); }}
.lb-best {{ font-weight: 700 !important; color: var(--text-0) !important;
            background: rgba(63, 185, 80, 0.10); border-radius: 4px; }}

/* Detail table */
.detail-table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
.detail-table thead th {{ background: var(--bg-2); color: var(--text-2); padding: 12px 12px; text-align: left;
                          font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;
                          border-bottom: 2px solid var(--border); position: sticky; top: 0; z-index: 1; cursor: pointer; }}
.detail-table thead th:hover {{ color: var(--text-1); }}
.detail-table td {{ padding: 10px 12px; border-bottom: 1px solid var(--bg-3); }}
.detail-row {{ transition: background 0.1s; }}
.detail-row:hover {{ background: var(--bg-2); }}
.detail-row.clickable {{ cursor: pointer; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; color: var(--text-2); }}

/* Variance indicators */
.cv-low {{ color: var(--green); }}
.cv-mid {{ color: var(--orange); }}
.cv-high {{ color: var(--red); }}
.cv-label {{ font-size: 10px; opacity: 0.7; }}

/* Expand rows */
.expand-indicator {{ color: var(--text-3); font-size: 10px; text-align: center; transition: transform 0.2s; }}
.expand-row td {{ padding: 0; }}
.expand-container {{ padding: 8px 16px 16px; }}
.trial-detail-row {{ background: var(--bg-2); border: 1px solid var(--border); border-radius: 8px; margin-bottom: 8px; overflow: hidden; }}
.trial-detail-header {{ display: flex; align-items: center; gap: 12px; padding: 10px 16px; flex-wrap: wrap; }}
.trial-num {{ font-weight: 700; color: var(--text-2); font-size: 12px; min-width: 50px; }}
.trial-reward-big {{ padding: 3px 12px; border-radius: 6px; font-weight: 700; font-size: 14px; font-variant-numeric: tabular-nums; }}
.trial-meta {{ color: var(--text-2); font-size: 12px; font-variant-numeric: tabular-nums; }}
.trial-tid {{ color: var(--text-3); font-family: monospace; font-size: 11px; flex: 1; text-align: right; }}
.code-btn {{ background: var(--bg-3); border: 1px solid var(--border); color: var(--blue); padding: 4px 12px;
            border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; font-family: monospace; }}
.code-btn:hover {{ background: var(--blue); color: #fff; }}
.trial-code-wrap {{ padding: 0 16px 12px; }}
.code-block {{ background: var(--bg-1); color: #e6edf3; padding: 16px 20px;
              font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; line-height: 1.6;
              overflow-x: auto; border-radius: 8px; border: 1px solid var(--border);
              max-height: 600px; overflow-y: auto; white-space: pre; tab-size: 4; margin: 0; }}

/* Info box */
.info-box {{ background: var(--bg-2); border: 1px solid var(--border); border-radius: 8px; padding: 16px 20px;
             margin-bottom: 24px; font-size: 13px; color: var(--text-2); line-height: 1.8; }}
.info-box strong {{ color: var(--text-1); }}
</style>
</head>
<body>
<div class="container">

<div class="header">
    <h1>SPSC Queue Benchmark</h1>
    <p class="subtitle">Single-Producer Single-Consumer lock-free queue optimization &mdash; agent throughput vs drogalis oracle</p>
    <div class="meta">
        <span><span class="pill">{len(trials)}</span> trials</span>
        <span><span class="pill">{len(models)}</span> models</span>
        <span><span class="pill">{n_attempts}</span> max attempts/model</span>
        <span><span class="pill">${total_cost:.2f}</span> total cost</span>
        <span><span class="pill">{total_tokens:,}</span> tokens</span>
    </div>
</div>

<div class="info-box">
    <strong>Scoring:</strong> reward = agent_throughput / drogalis_oracle_throughput (median of 11 interleaved paired rounds).
    <strong>1.0x</strong> = matched the best known human SPSC queue implementation.
    <strong>0.0x</strong> = build or validation failure.
    Agent starts from a naive <code>std::mutex</code> baseline.
</div>

<div class="tabs">
    <div class="tab active" onclick="showTab('leaderboard',this)">Leaderboard</div>
    <div class="tab" onclick="showTab('chart',this)">Chart</div>
    <div class="tab" onclick="showTab('details',this)">Trials &amp; Code</div>
</div>

<div id="leaderboard" class="tab-content active">
    <table class="lb-table" id="lb-table">
        <thead><tr>
            <th onclick="sortLB(0)">Rank</th>
            <th onclick="sortLB(1)" style="text-align:left">Model</th>
            <th onclick="sortLB(2)">Median</th>
            <th onclick="sortLB(3)">Best</th>
            <th onclick="sortLB(4)">Mean</th>
            <th onclick="sortLB(5)">Variance</th>
            <th onclick="sortLB(6)">Pass Rate</th>
            <th onclick="sortLB(7)">Total Cost</th>
            <th onclick="sortLB(8)">Avg Time</th>
            <th onclick="sortLB(9)">Avg Steps</th>
            <th onclick="sortLB(10)">Avg Tokens</th>
            <th onclick="sortLB(11)">Errors</th>
        </tr></thead>
        <tbody>{lb_rows}</tbody>
    </table>
</div>

<div id="chart" class="tab-content">
    <p style="color:var(--text-2);font-size:13px;margin-bottom:20px">Median speedup vs drogalis oracle (1.0x = matched oracle). Sorted by median.</p>
    <div class="bar-chart" style="padding-right:80px">
        {bar_rows}
    </div>
</div>

<div id="details" class="tab-content">
    <p style="color:var(--text-2);font-size:13px;margin-bottom:16px">Click any row to expand individual trials with timing, cost, and solution code.</p>
    <table class="detail-table" id="detail-table">
        <thead><tr>
            <th onclick="sortDT(0)">Model</th>
            <th onclick="sortDT(1)">Median</th>
            <th onclick="sortDT(2)">Mean</th>
            <th onclick="sortDT(3)">Best</th>
            <th onclick="sortDT(4)">Worst</th>
            <th onclick="sortDT(5)">Variance</th>
            <th onclick="sortDT(6)">Pass Rate</th>
            <th onclick="sortDT(7)">Avg Time</th>
            <th onclick="sortDT(8)">Cost</th>
            <th></th>
        </tr></thead>
        <tbody>{detail_rows}</tbody>
    </table>
</div>

</div>
<script>
function showTab(id, el) {{
    document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(e => e.classList.remove('active'));
    document.getElementById(id).classList.add('active');
    el.classList.add('active');
}}
function toggleCode(id) {{
    const el = document.getElementById(id);
    if (el) {{
        const show = el.style.display === 'none';
        el.style.display = show ? '' : 'none';
        if (show) el.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
    }}
}}
let lbDir = {{}};
function sortLB(col) {{
    lbDir[col] = !(lbDir[col] || false);
    const table = document.getElementById('lb-table');
    const tbody = table.querySelector('tbody');
    const ths = table.querySelectorAll('thead th');
    ths.forEach((th, i) => {{ th.classList.remove('sort-asc','sort-desc'); if (i===col) th.classList.add(lbDir[col]?'sort-asc':'sort-desc'); }});
    const rows = Array.from(tbody.querySelectorAll('tr.lb-row'));
    rows.sort((a, b) => {{
        let va = a.cells[col]?.textContent.trim() || '';
        let vb = b.cells[col]?.textContent.trim() || '';
        const na = parseFloat(va.replace(/[^0-9.-]/g, ''));
        const nb = parseFloat(vb.replace(/[^0-9.-]/g, ''));
        if (!isNaN(na) && !isNaN(nb)) return lbDir[col] ? na - nb : nb - na;
        return lbDir[col] ? va.localeCompare(vb) : vb.localeCompare(va);
    }});
    rows.forEach(r => tbody.appendChild(r));
}}
let dtDir = {{}};
function sortDT(col) {{
    dtDir[col] = !(dtDir[col] || false);
    const tbody = document.querySelector('#detail-table tbody');
    const rows = Array.from(tbody.querySelectorAll('tr.detail-row'));
    const pairs = rows.map(r => [r, r.nextElementSibling?.classList.contains('expand-row') ? r.nextElementSibling : null]);
    pairs.sort((a, b) => {{
        let va = a[0].cells[col]?.textContent.trim() || '';
        let vb = b[0].cells[col]?.textContent.trim() || '';
        const na = parseFloat(va.replace(/[^0-9.-]/g, ''));
        const nb = parseFloat(vb.replace(/[^0-9.-]/g, ''));
        if (!isNaN(na) && !isNaN(nb)) return dtDir[col] ? na - nb : nb - na;
        return dtDir[col] ? va.localeCompare(vb) : vb.localeCompare(va);
    }});
    pairs.forEach(([row, exp]) => {{ tbody.appendChild(row); if (exp) tbody.appendChild(exp); }});
}}
</script>
</body></html>"""


if __name__ == "__main__":
    main()
