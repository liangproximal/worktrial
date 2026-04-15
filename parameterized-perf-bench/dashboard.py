#!/usr/bin/env python3
"""Generate an HTML dashboard for parameterized task results.

Scans all job directories for kv-*, sort-*, pcq-* trials.
Shows results ranked by metric, with solution code extracted from trajectories/artifacts.

Usage: python3 parameterized-tasks/dashboard.py [jobs_dir] [output_html]
"""
import argparse
import html as html_mod
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

_ap = argparse.ArgumentParser()
_ap.add_argument("--jobs-dir", default="jobs")
_ap.add_argument("--output", default="parameterized-tasks/dashboard.html")
_ap.add_argument("--job-filter", default=None, help="only include jobs whose dir name contains this substring")
_ap.add_argument("--title", default="Parameterized Systems Bench")
_args = _ap.parse_args()
JOBS_DIR = Path(_args.jobs_dir)
OUTPUT = _args.output
JOB_FILTER = _args.job_filter
TITLE = _args.title


def extract_solution_from_trajectory(traj_path: Path) -> str:
    """Extract the last solution.cpp the agent wrote from trajectory.json."""
    try:
        traj = json.loads(traj_path.read_text())
    except Exception:
        return ""

    last_solution = ""
    steps = traj.get("steps") or []
    for step in steps:
        tool_calls = step.get("tool_calls") or []
        for tc in tool_calls:
            args = tc.get("arguments") or {}
            keystrokes = args.get("keystrokes", "")
            # Look for heredoc writes to solution.cpp or solution.h
            if "solution.cpp" in keystrokes and ("cat >" in keystrokes or "cat>>" in keystrokes):
                last_solution = keystrokes
    return last_solution


def parse_trial(trial_dir: Path) -> dict | None:
    reward_txt = trial_dir / "verifier" / "reward.txt"
    if not reward_txt.exists():
        return None
    try:
        reward = float(reward_txt.read_text().strip())
    except Exception:
        return None

    # Get config
    config = {}
    config_file = trial_dir / "config.json"
    if config_file.exists():
        try:
            config = json.loads(config_file.read_text())
        except Exception:
            pass

    agent_cfg = config.get("agent") or {}
    model = agent_cfg.get("model_name") or "unknown"
    timer = agent_cfg.get("env", {}).get("TIMER_BUDGET_SEC", "none")

    # Get result.json for timing/cost
    result = {}
    result_file = trial_dir / "result.json"
    if result_file.exists():
        try:
            result = json.loads(result_file.read_text())
        except Exception:
            pass

    duration_sec = 0.0
    started = result.get("started_at", "")
    finished = result.get("finished_at", "")
    if started and finished:
        try:
            t0 = datetime.fromisoformat(started.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(finished.replace("Z", "+00:00"))
            duration_sec = (t1 - t0).total_seconds()
        except Exception:
            pass

    # Get cost/tokens from trajectory
    traj_file = trial_dir / "agent" / "trajectory.json"
    cost_usd = 0.0
    tokens_total = 0
    n_steps = 0
    if traj_file.exists():
        try:
            traj = json.loads(traj_file.read_text())
            fm = traj.get("final_metrics") or {}
            tokens_total = fm.get("total_prompt_tokens", 0) + fm.get("total_completion_tokens", 0)
            cost_usd = fm.get("total_cost_usd", 0.0)
            n_steps = len(traj.get("steps") or [])
        except Exception:
            pass

    # Get solution code from artifacts or trajectory
    solution_code = ""
    artifacts_dir = trial_dir / "artifacts"
    if artifacts_dir.exists():
        for f in sorted(artifacts_dir.iterdir()):
            if f.suffix in (".cpp", ".h", ".hpp") and f.name != "manifest.json":
                try:
                    solution_code += f"// ─── {f.name} ───\n{f.read_text()}\n"
                except Exception:
                    pass

    if not solution_code and traj_file.exists():
        solution_code = extract_solution_from_trajectory(traj_file)

    task_name = config.get("task", {}).get("path", trial_dir.name.rsplit("__", 1)[0])

    # Infer metric from task name
    metric = "avg_throughput"
    if "-p99" in task_name:
        metric = "p99"
    elif "-max" in task_name:
        metric = "max_any"
    elif "-weighted" in task_name:
        metric = "weighted"

    return {
        "trial_id": trial_dir.name,
        "trial_path": str(trial_dir),
        "task": task_name,
        "model": model,
        "reward": reward,
        "metric": metric,
        "timer": timer,
        "duration_sec": duration_sec,
        "cost_usd": cost_usd,
        "tokens_total": tokens_total,
        "steps": n_steps,
        "solution_code": solution_code,
        "job": trial_dir.parent.name,
    }


def main():
    all_trials = []
    for job_dir in sorted(JOBS_DIR.iterdir()):
        if not job_dir.is_dir():
            continue
        if JOB_FILTER and JOB_FILTER not in job_dir.name:
            continue
        for trial_dir in sorted(job_dir.iterdir()):
            if not trial_dir.is_dir():
                continue
            name = trial_dir.name
            # Only parameterized tasks
            if not any(name.startswith(p) for p in ("kv-", "sort-", "pcq-")):
                continue
            # Filter out legacy/easy tasks
            EXCLUDE = ("kv-easy-", "kv-medium-", "kv-hard-", "pcq-easy-", "pcq-medium-", "pcq-hard-", "sort-easy-", "sort-medium-", "sort-hard-")
            if any(name.startswith(p) for p in EXCLUDE):
                continue
            data = parse_trial(trial_dir)
            if data:
                m = data.get("model") or ""
                ms = m.split("/")[-1]
                if ms in ("gpt-5", "unknown", "") or "gpt-5" == ms:
                    continue
                all_trials.append(data)

    if not all_trials:
        print("No parameterized task results found!", file=sys.stderr)
        sys.exit(1)

    # Sort by reward descending
    all_trials.sort(key=lambda t: -t["reward"])

    # Group by task
    by_task = defaultdict(list)
    for t in all_trials:
        by_task[t["task"]].append(t)

    # Group by (task, model) for summary
    by_task_model = defaultdict(list)
    for t in all_trials:
        by_task_model[(t["task"], t["model"])].append(t)

    # Attach task definitions (instruction.md + task.toml) when available
    task_info = {}
    repo_root = JOBS_DIR.parent
    for t_name in set(t["task"] for t in all_trials):
        task_dir = repo_root / t_name
        instr = ""
        toml = ""
        if (task_dir / "instruction.md").exists():
            try: instr = (task_dir / "instruction.md").read_text()
            except OSError: pass
        if (task_dir / "task.toml").exists():
            try: toml = (task_dir / "task.toml").read_text()
            except OSError: pass
        task_info[t_name] = {"instruction": instr, "toml": toml}

    tasks = sorted(set(t["task"] for t in all_trials))
    models = sorted(set(t["model"] for t in all_trials))

    short_model = lambda m: m.split("/")[-1] if "/" in m else m

    # Normalize model names to short form for comparison
    for t in all_trials:
        t["model_short"] = short_model(t["model"])
    models_short = sorted(set(t["model_short"] for t in all_trials))

    # Load LLM summaries cache
    import hashlib
    summaries_cache = {}
    sc_path = Path("parameterized-tasks/summaries_cache.json")
    if sc_path.exists():
        try: summaries_cache = json.loads(sc_path.read_text())
        except (OSError, json.JSONDecodeError): pass
    for t in all_trials:
        if t["solution_code"]:
            h = hashlib.sha1(t["solution_code"].encode()).hexdigest()
            t["summary"] = summaries_cache.get(h, "")
        else:
            t["summary"] = ""

    html = render(all_trials, tasks, models, by_task, by_task_model, short_model, models_short, task_info)
    Path(OUTPUT).write_text(html)
    print(f"Wrote {OUTPUT} ({len(all_trials)} trials, {len(models)} models, {len(tasks)} tasks)")


def rc(val):
    if val is None: return "#1c2028", "#484f58"
    if val == 0: return "#3d1214", "#f85149"
    if val < 1.0: return "#3b2607", "#f0883e"
    if val < 1.5: return "#1c2028", "#8b949e"
    if val < 3.0: return "#0c2d6b", "#58a6ff"
    if val < 10.0: return "#0d3117", "#3fb950"
    if val < 50: return "#0d3117", "#39d353"
    return "#3b2f04", "#f0e68c"


def metric_badge(metric):
    colors = {
        "avg_throughput": ("#0c2d6b", "#58a6ff", "AVG"),
        "p99": ("#2d1b69", "#b388ff", "P99"),
        "max_any": ("#3d1214", "#f85149", "MAX"),
        "weighted": ("#3b2607", "#f0883e", "WGT"),
    }
    bg, fg, label = colors.get(metric, ("#1c2028", "#8b949e", "?"))
    return f'<span class="metric-badge" style="background:{bg};color:{fg}">{label}</span>'


def render(all_trials, tasks, models, by_task, by_task_model, short_model, models_short, task_info):
    total_cost = sum(t["cost_usd"] for t in all_trials)
    total_tokens = sum(t["tokens_total"] for t in all_trials)

    # === SUMMARY CARDS ===
    # Best result per task
    summary_rows = ""
    for task in tasks:
        trials = by_task[task]
        best = max(trials, key=lambda t: t["reward"])
        bg, fg = rc(best["reward"])
        reward_str = f"{best['reward']:.2f}x" if best["reward"] < 1000 else f"{best['reward']:.0f}x"

        all_rewards = " / ".join(f"{t['reward']:.2f}x ({short_model(t['model'])})" for t in sorted(trials, key=lambda t: -t["reward"])[:5])

        summary_rows += f"""<tr class="summary-row">
            <td class="task-cell">{task}</td>
            <td>{metric_badge(best['metric'])}</td>
            <td class="reward-cell" style="background:{bg};color:{fg}">{reward_str}</td>
            <td>{short_model(best['model'])}</td>
            <td class="num">{best['timer']}</td>
            <td class="num">{best['duration_sec']:.0f}s</td>
            <td class="num">${best['cost_usd']:.2f}</td>
            <td class="num">{len(trials)}</td>
        </tr>"""

    # === TASK × MODEL MATRIX ===
    # For each (task, model), find best trial; render sortable table
    tm_best = {}
    tm_trials = defaultdict(list)
    for t in all_trials:
        tm_trials[(t["task"], t["model_short"])].append(t)
    import statistics as _stat
    for key, trials in tm_trials.items():
        sorted_trials = sorted(trials, key=lambda t: t["reward"])
        median_trial = sorted_trials[len(sorted_trials)//2]
        median_reward = _stat.median(t["reward"] for t in trials)
        # Attach synthesized reward to the representative trial (for display)
        rep = dict(median_trial)
        rep["reward"] = median_reward
        tm_best[key] = rep

    matrix_header = "<th class='task-cell-h'>Task</th><th>Metric</th>" + "".join(
        f"<th class='model-col' onclick=\"sortMatrix({i+2})\">{m}</th>" for i, m in enumerate(models_short)
    )

    matrix_rows = ""
    code_idx = [0]
    def code_id_next():
        code_idx[0] += 1
        return f"mx-{code_idx[0]}"

    extra_code_rows = []
    # Per-model cumulative for ultimate score (geomean of best-per-task across tasks where model ran)
    import math
    model_scores = {m: [] for m in models_short}
    model_wins = {m: 0 for m in models_short}
    for task in tasks:
        trials_task = by_task[task]
        metric = trials_task[0]["metric"] if trials_task else ""
        # find winner for this row
        row_best_model = None
        row_best_reward = -1
        for m in models_short:
            tb = tm_best.get((task, m))
            if tb and tb["reward"] > row_best_reward:
                row_best_reward = tb["reward"]
                row_best_model = m
        if row_best_model:
            model_wins[row_best_model] += 1

        cells = ""
        for m in models_short:
            tb = tm_best.get((task, m))
            if tb is None:
                cells += '<td class="mx-cell mx-empty">—</td>'
                continue
            r = tb["reward"]
            model_scores[m].append(r)
            bg, fg = rc(r)
            rstr = f"{r:.2f}" if r < 100 else f"{r:.0f}"
            cid = code_id_next()
            has_code = bool(tb["solution_code"])
            n_trials = len(tm_trials[(task, m)])
            extras = f" <span class='n-indicator'>×{n_trials}</span>" if n_trials > 1 else ""
            click = f"onclick=\"toggleCode('{cid}')\"" if has_code else ""
            is_winner = (m == row_best_model)
            crown = "👑 " if is_winner else ""
            winner_class = " mx-winner" if is_winner else ""
            cells += f'<td class="mx-cell{winner_class}" style="background:{bg};color:{fg}" {click} title="{tb["model"]} | {tb["duration_sec"]:.0f}s | ${tb["cost_usd"]:.2f}">{crown}{rstr}{extras}</td>'
            if has_code:
                code_escaped = html_mod.escape(tb["solution_code"])
                extra_code_rows.append((cid, task, m, r, code_escaped, tb))
        bg_best, fg_best = rc(row_best_reward)
        task_cid = f"task-{task}"
        matrix_rows += f"""<tr class='mx-row'>
            <td class='task-cell task-link' onclick="toggleCode('{task_cid}')" title='Click to view workload'>📋 {task}</td>
            <td>{metric_badge(metric)}</td>
            {cells}
        </tr>"""
        # Add workload overlay
        info = task_info.get(task, {})
        instr = html_mod.escape(info.get("instruction",""))[:8000]
        toml = html_mod.escape(info.get("toml",""))
        extra_code_rows.append((task_cid, task, "workload", 0.0,
            f"<strong>task.toml</strong>\n{toml}\n\n<strong>instruction.md</strong>\n{instr}",
            {"duration_sec":0,"cost_usd":0,"steps":0}))

    # Ultimate score row: geomean of best-per-task for each model
    def geomean(xs):
        if not xs: return 0.0
        xs = [max(x, 1e-6) for x in xs]
        return math.exp(sum(math.log(x) for x in xs) / len(xs))
    score_cells = ""
    best_score = max((geomean(model_scores[m]) for m in models_short), default=0)
    for m in models_short:
        g = geomean(model_scores[m])
        n = len(model_scores[m])
        bg, fg = rc(g)
        is_best = (g == best_score and g > 0)
        crown = "👑 " if is_best else ""
        score_cells += f'<td class="mx-cell mx-score" style="background:{bg};color:{fg}">{crown}{g:.2f}<div class="mx-sub">n={n}, wins={model_wins[m]}</div></td>'
    ultimate_row = f"""<tr class='mx-ultimate'>
        <td class='task-cell' style='font-weight:700;color:var(--text-0)'>ULTIMATE (geomean)</td>
        <td></td>
        {score_cells}
    </tr>"""
    matrix_rows = ultimate_row + matrix_rows

    # Code overlay rows (rendered separately, shown via toggle)
    code_overlays = ""
    for cid, task, m, r, code_escaped, tb in extra_code_rows:
        summary = tb.get("summary","") if isinstance(tb, dict) else ""
        summary_html = f"<div class='summary-box'>💡 {html_mod.escape(summary)}</div>" if summary else ""
        code_overlays += f"""<div class='code-overlay' id='{cid}' style='display:none'>
            <div class='code-overlay-header'>
                <strong>{task}</strong> · {m} · <span style='color:#3fb950'>{r:.2f}x</span>
                <span style='margin-left:auto;color:#8b949e'>{tb.get('duration_sec',0):.0f}s · ${tb.get('cost_usd',0):.2f} · {tb.get('steps',0)} steps</span>
                <button class='code-btn' onclick="toggleCode('{cid}')" style='margin-left:12px'>Close</button>
            </div>
            {summary_html}
            <pre class='code-block'>{code_escaped}</pre>
        </div>"""

    # === ALL TRIALS TABLE ===
    trial_rows = ""
    for idx, t in enumerate(all_trials):
        bg, fg = rc(t["reward"])
        reward_str = f"{t['reward']:.2f}x" if t["reward"] < 1000 else f"{t['reward']:.0f}x"
        code_escaped = html_mod.escape(t["solution_code"]) if t["solution_code"] else ""
        code_id = f"code-{idx}"
        has_code = bool(t["solution_code"])
        code_btn = f'<button class="code-btn" onclick="event.stopPropagation();toggleCode(\'{code_id}\')">Code</button>' if has_code else ''
        code_block = f'<tr class="code-row" id="{code_id}" style="display:none"><td colspan="10"><pre class="code-block">{code_escaped}</pre></td></tr>' if has_code else ''

        trial_rows += f"""<tr class="detail-row">
            <td class="task-cell">{t['task']}</td>
            <td>{metric_badge(t['metric'])}</td>
            <td class="reward-cell" style="background:{bg};color:{fg}">{reward_str}</td>
            <td>{short_model(t['model'])}</td>
            <td class="num">{t['timer']}</td>
            <td class="num">{t['steps']}</td>
            <td class="num">{t['duration_sec']:.0f}s</td>
            <td class="num">${t['cost_usd']:.2f}</td>
            <td class="num">{t['tokens_total']:,}</td>
            <td>{code_btn}</td>
        </tr>{code_block}"""

    # === METRIC COMPARISON (key insight visualization) ===
    # Group results by metric type to show difficulty gradient
    metric_groups = defaultdict(list)
    for t in all_trials:
        metric_groups[t["metric"]].append(t)

    metric_comparison = ""
    for metric_name, display in [("avg_throughput", "Average Throughput"), ("p99", "P99 Latency"), ("max_any", "Worst-Case"), ("weighted", "Weighted")]:
        trials = metric_groups.get(metric_name, [])
        if not trials:
            continue
        best = max(trials, key=lambda t: t["reward"])
        avg_reward = sum(t["reward"] for t in trials) / len(trials)
        metric_comparison += f"""<div class="metric-card">
            <div class="metric-card-header">{metric_badge(metric_name)} {display}</div>
            <div class="metric-card-best">{best['reward']:.2f}x</div>
            <div class="metric-card-detail">best of {len(trials)} trials<br>avg: {avg_reward:.2f}x</div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Parameterized Tasks Dashboard</title>
<style>
:root {{
    --bg-0: #0a0e14; --bg-1: #0d1117; --bg-2: #161b22; --bg-3: #21262d;
    --border: #30363d; --text-0: #f0f6fc; --text-1: #c9d1d9; --text-2: #8b949e; --text-3: #484f58;
    --blue: #58a6ff; --green: #3fb950; --red: #f85149; --orange: #f0883e; --yellow: #f0e68c; --purple: #b388ff;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
       background: var(--bg-0); color: var(--text-1); line-height: 1.5; }}
.container {{ max-width: 1400px; margin: 0 auto; padding: 32px 24px; }}

.header {{ margin-bottom: 32px; }}
.header h1 {{ font-size: 28px; color: var(--text-0); font-weight: 800; letter-spacing: -1px; }}
.header .subtitle {{ color: var(--text-2); font-size: 14px; margin-top: 4px; }}
.header .meta {{ color: var(--text-2); font-size: 13px; margin-top: 12px; display: flex; gap: 16px; flex-wrap: wrap; }}
.pill {{ background: var(--bg-2); padding: 2px 10px; border-radius: 12px; font-weight: 600; color: var(--text-1); }}

/* Metric comparison cards */
.metric-cards {{ display: flex; gap: 16px; margin-bottom: 32px; flex-wrap: wrap; }}
.metric-card {{ background: var(--bg-1); border: 1px solid var(--border); border-radius: 12px; padding: 20px; min-width: 200px; flex: 1; }}
.metric-card-header {{ font-size: 14px; color: var(--text-2); margin-bottom: 8px; display: flex; align-items: center; gap: 8px; }}
.metric-card-best {{ font-size: 32px; font-weight: 800; color: var(--text-0); }}
.metric-card-detail {{ font-size: 12px; color: var(--text-3); margin-top: 4px; }}

.metric-badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 10px; font-weight: 700;
                 letter-spacing: 0.5px; font-family: monospace; }}

.tabs {{ display: flex; gap: 2px; margin-bottom: 24px; background: var(--bg-2); border-radius: 10px; padding: 4px; width: fit-content; }}
.tab {{ padding: 8px 20px; border-radius: 8px; cursor: pointer; color: var(--text-2); font-size: 14px; font-weight: 500; transition: all 0.15s; user-select: none; }}
.tab:hover {{ color: var(--text-1); background: var(--bg-3); }}
.tab.active {{ background: var(--blue); color: #fff; }}
.tab-content {{ display: none; }}
.tab-content.active {{ display: block; }}

table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
thead th {{ background: var(--bg-2); color: var(--text-2); padding: 12px 12px; text-align: left;
           font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;
           border-bottom: 2px solid var(--border); position: sticky; top: 0; z-index: 1; cursor: pointer; }}
thead th:hover {{ color: var(--text-1); }}
td {{ padding: 10px 12px; border-bottom: 1px solid var(--bg-3); }}
.task-cell {{ font-family: 'JetBrains Mono', monospace; font-size: 12px; white-space: nowrap; font-weight: 500; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; color: var(--text-2); }}
.reward-cell {{ font-weight: 700; text-align: right; border-radius: 4px; padding: 6px 12px; font-variant-numeric: tabular-nums; }}
.summary-row:hover, .detail-row:hover {{ background: var(--bg-2); }}

.code-btn {{ background: var(--bg-3); border: 1px solid var(--border); color: var(--blue); padding: 3px 10px;
            border-radius: 6px; font-size: 11px; font-weight: 600; cursor: pointer; font-family: monospace; }}
.code-btn:hover {{ background: var(--blue); color: #fff; }}
.code-row td {{ padding: 0 12px 12px; }}
.code-block {{ background: var(--bg-1); color: #e6edf3; padding: 16px 20px;
              font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; line-height: 1.6;
              overflow-x: auto; border-radius: 8px; border: 1px solid var(--border);
              max-height: 500px; overflow-y: auto; white-space: pre; tab-size: 4; margin: 0; }}

.controls {{ display: flex; gap: 12px; margin-bottom: 16px; align-items: center; }}
.search-box {{ background: var(--bg-1); border: 1px solid var(--border); color: var(--text-1);
              padding: 10px 16px; border-radius: 8px; width: 360px; font-size: 14px; outline: none; }}
.search-box:focus {{ border-color: var(--blue); }}

.insight-box {{ background: var(--bg-1); border-left: 4px solid var(--blue); border-radius: 0 8px 8px 0;
               padding: 16px 20px; margin-bottom: 24px; }}
.insight-box h3 {{ color: var(--text-0); font-size: 14px; margin-bottom: 8px; }}
.insight-box p {{ color: var(--text-2); font-size: 13px; line-height: 1.6; }}

/* Task × Model matrix */
.mx-table {{ font-size: 12px; }}
.mx-table thead th {{ white-space: nowrap; }}
.mx-table th.model-col {{ text-align: center; font-size: 10px; padding: 10px 6px; min-width: 68px; }}
.mx-table td.mx-cell {{ text-align: center; font-variant-numeric: tabular-nums; font-weight: 600;
                        padding: 8px 6px; border-radius: 4px; cursor: pointer; transition: transform 0.1s; }}
.mx-table td.mx-cell:hover {{ transform: scale(1.08); outline: 1px solid var(--text-2); }}
.mx-table td.mx-winner {{ font-weight: 800; outline: 2px solid #f0e68c; outline-offset: -2px; }}
.mx-table tr.mx-ultimate td {{ border-top: 2px solid var(--border); border-bottom: 2px solid var(--border); padding: 12px 6px; }}
.mx-table td.mx-score {{ font-size: 14px; font-weight: 800; }}
.mx-sub {{ font-size: 9px; color: rgba(255,255,255,0.55); font-weight: 500; margin-top: 2px; }}
.mx-table td.mx-empty {{ cursor: default; color: var(--text-3); background: transparent; }}
.task-link {{ cursor: pointer; color: var(--blue) !important; }}
.task-link:hover {{ text-decoration: underline; }}
.summary-box {{ background: #1a2332; border-left: 3px solid var(--blue); padding: 10px 14px; margin-bottom: 12px;
               color: var(--text-1); font-size: 13px; border-radius: 4px; }}
.mx-table td.mx-empty:hover {{ transform: none; outline: none; }}
.n-indicator {{ font-size: 9px; color: rgba(255,255,255,0.5); font-weight: 400; }}

.code-overlay {{ position: fixed; top: 5%; left: 5%; right: 5%; bottom: 5%; background: var(--bg-1);
                border: 1px solid var(--border); border-radius: 12px; padding: 20px; z-index: 100;
                box-shadow: 0 20px 60px rgba(0,0,0,0.8); display: flex; flex-direction: column; }}
.code-overlay-header {{ display: flex; align-items: center; gap: 8px; padding-bottom: 12px;
                        border-bottom: 1px solid var(--border); margin-bottom: 12px; color: var(--text-1); }}
.code-overlay .code-block {{ flex: 1; max-height: none; }}
</style>
</head>
<body>
<div class="container">

<div class="header">
    <h1>Parameterized Systems Bench</h1>
    <div class="subtitle">KV store, sort, and queue optimization tasks with metric-as-a-dimension</div>
    <div class="meta">
        <span><span class="pill">{len(all_trials)}</span> trials</span>
        <span><span class="pill">{len(models)}</span> models</span>
        <span><span class="pill">{len(tasks)}</span> tasks</span>
        <span><span class="pill">${total_cost:.2f}</span> total cost</span>
    </div>
</div>

<div class="insight-box">
    <h3>Key finding: metric changes difficulty dramatically</h3>
    <p>Same KV store interface, same workload shape, but changing the optimization objective from average throughput to worst-case latency
    drops the achievable speedup from ~17x to ~1.2x. The optimal data structure is fundamentally different for each metric.
    This creates a natural difficulty gradient for RL training without changing the task interface.</p>
</div>

<div class="metric-cards">
    {metric_comparison}
</div>

<div class="tabs">
    <div class="tab active" onclick="showTab('matrix',this)">Task × Model</div>
    <div class="tab" onclick="showTab('summary',this)">Best per Task</div>
    <div class="tab" onclick="showTab('all',this)">All Trials</div>
</div>

<div id="matrix" class="tab-content active">
    <div class="insight-box" style="margin-bottom:16px">
        <p style="color:var(--text-2);font-size:12px">Cell = median-of-k speedup for (task, model). Click a cell to view the median-trial solution. Hover for details.</p>
    </div>
    <div style="overflow-x:auto">
    <table id="matrix-table" class="mx-table">
        <thead><tr>{matrix_header}</tr></thead>
        <tbody>{matrix_rows}</tbody>
    </table>
    </div>
    {code_overlays}
</div>

<div id="summary" class="tab-content">
    <table id="summary-table">
        <thead><tr>
            <th onclick="sortTable('summary-table',0)">Task</th>
            <th>Metric</th>
            <th onclick="sortTable('summary-table',2)">Best Reward</th>
            <th onclick="sortTable('summary-table',3)">Model</th>
            <th>Timer</th>
            <th onclick="sortTable('summary-table',5)">Duration</th>
            <th onclick="sortTable('summary-table',6)">Cost</th>
            <th onclick="sortTable('summary-table',7)">Trials</th>
        </tr></thead>
        <tbody>{summary_rows}</tbody>
    </table>
</div>

<div id="all" class="tab-content">
    <div class="controls">
        <input type="text" class="search-box" id="filter" placeholder="Filter by task, model, or metric..." oninput="filterRows()">
    </div>
    <table id="all-table">
        <thead><tr>
            <th onclick="sortTable('all-table',0)">Task</th>
            <th>Metric</th>
            <th onclick="sortTable('all-table',2)">Reward</th>
            <th onclick="sortTable('all-table',3)">Model</th>
            <th>Timer</th>
            <th onclick="sortTable('all-table',5)">Steps</th>
            <th onclick="sortTable('all-table',6)">Duration</th>
            <th onclick="sortTable('all-table',7)">Cost</th>
            <th onclick="sortTable('all-table',8)">Tokens</th>
            <th></th>
        </tr></thead>
        <tbody>{trial_rows}</tbody>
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
    if (el) el.style.display = el.style.display === 'none' ? '' : 'none';
}}
let mxSortDir = {{}};
function sortMatrix(col) {{
    mxSortDir[col] = !(mxSortDir[col] || false);
    const tbody = document.querySelector('#matrix-table tbody');
    const rows = Array.from(tbody.querySelectorAll('tr'));
    rows.sort((a, b) => {{
        const va = parseFloat(a.cells[col]?.textContent.replace(/[^0-9.-]/g,'')) || -1;
        const vb = parseFloat(b.cells[col]?.textContent.replace(/[^0-9.-]/g,'')) || -1;
        return mxSortDir[col] ? va - vb : vb - va;
    }});
    rows.forEach(r => tbody.appendChild(r));
}}
function filterRows() {{
    const q = document.getElementById('filter').value.toLowerCase();
    document.querySelectorAll('#all-table tbody tr.detail-row').forEach(row => {{
        row.style.display = row.textContent.toLowerCase().includes(q) ? '' : 'none';
    }});
}}
let sortDirs = {{}};
function sortTable(tableId, col) {{
    const key = tableId + '-' + col;
    sortDirs[key] = !(sortDirs[key] || false);
    const tbody = document.querySelector('#' + tableId + ' tbody');
    const rows = Array.from(tbody.querySelectorAll('tr')).filter(r => !r.classList.contains('code-row'));
    const pairs = rows.map(r => {{
        const next = r.nextElementSibling;
        return [r, next && next.classList.contains('code-row') ? next : null];
    }});
    pairs.sort((a, b) => {{
        let va = a[0].cells[col]?.textContent.trim() || '';
        let vb = b[0].cells[col]?.textContent.trim() || '';
        const na = parseFloat(va.replace(/[^0-9.-]/g, ''));
        const nb = parseFloat(vb.replace(/[^0-9.-]/g, ''));
        if (!isNaN(na) && !isNaN(nb)) return sortDirs[key] ? na - nb : nb - na;
        return sortDirs[key] ? va.localeCompare(vb) : vb.localeCompare(va);
    }});
    pairs.forEach(([row, code]) => {{ tbody.appendChild(row); if (code) tbody.appendChild(code); }});
}}
</script>
</body></html>"""


if __name__ == "__main__":
    main()
