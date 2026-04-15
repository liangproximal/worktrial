#!/usr/bin/env python3
"""Generate results.html dashboard from Harbor sweep jobs.

Usage: python3 generate_results.py [jobs_dir] [output_html]
"""
import json
import sys
import html as html_mod
import math
from pathlib import Path
from collections import defaultdict
from statistics import median, stdev
from datetime import datetime

JOBS_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("jobs")
OUTPUT = sys.argv[2] if len(sys.argv) > 2 else "results.html"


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

    def _span(seg: dict) -> float:
        s, f = seg.get("started_at", ""), seg.get("finished_at", "")
        if not s or not f: return 0.0
        try:
            return (datetime.fromisoformat(f.replace("Z", "+00:00"))
                  - datetime.fromisoformat(s.replace("Z", "+00:00"))).total_seconds()
        except Exception:
            return 0.0
    duration_sec = _span(r.get("agent_execution") or {})  # agent-only wall time
    if not duration_sec:
        duration_sec = _span({"started_at": r.get("started_at", ""), "finished_at": r.get("finished_at", "")})

    agent_info = r.get("agent_info") or {}
    model_info = agent_info.get("model_info") or {}
    model_name = model_info.get("name", "unknown")
    model_provider = model_info.get("provider", "")
    task_name = r.get("task_name", trial_dir.name)

    ar = r.get("agent_result") or {}
    tokens_prompt = ar.get("n_input_tokens", 0) or 0
    tokens_completion = ar.get("n_output_tokens", 0) or 0
    cost_usd = ar.get("cost_usd", 0.0) or 0.0
    n_steps = (ar.get("metadata") or {}).get("n_episodes", 0) or 0
    if not n_steps:
        agent_dir = trial_dir / "agent"
        if agent_dir.exists():
            n_steps = sum(1 for p in agent_dir.iterdir() if p.is_dir() and p.name.startswith("episode-"))

    exc = r.get("exception_info")
    error = exc.get("exception_type", "") if exc else ""

    # Read ALL source files from artifacts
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


def geomean(vals):
    if not vals:
        return 0
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def main():
    all_trials = []
    for job_dir in sorted(JOBS_DIR.iterdir()):
        if not job_dir.is_dir() or not job_dir.name.startswith("sweep-"):
            continue
        for trial_dir in sorted(job_dir.iterdir()):
            if not trial_dir.is_dir():
                continue
            if not (trial_dir / "result.json").exists():
                continue
            data = parse_trial(trial_dir)
            if data:
                data["job"] = job_dir.name
                all_trials.append(data)

    sweep_trials = [t for t in all_trials if t["job"].startswith("sweep-v2-") or t["job"].startswith("sweep-v3-")]
    trials = sweep_trials if sweep_trials else all_trials
    n_before = len(trials)
    trials = [t for t in trials if not (t["reward"] == 0 and t["steps"] == 0)]
    print(f"Filtered {n_before - len(trials)} infra-failure trials (reward=0 AND steps=0)")
    # Drop qwen3-8b
    trials = [t for t in trials if "qwen3-8b" not in t["model"]]
    # Cap at first 63 valid trials per model
    by_model: dict = defaultdict(list)
    for t in sorted(trials, key=lambda x: (x.get("job", ""), x.get("trial_id", ""))):
        if len(by_model[t["model"]]) < 63:
            by_model[t["model"]].append(t)
    trials = [t for ml in by_model.values() for t in ml]
    print(f"After drop qwen3-8b + cap 63/model: {len(trials)} trials across {len(by_model)} models")

    agg = defaultdict(list)
    for t in trials:
        agg[(t["task"], t["model"])].append(t)

    tasks = sorted(set(t["task"] for t in trials))
    models = sorted(set(t["model"] for t in trials))

    # Per-task-model aggregates
    task_model_agg = {}
    for (task, model), tt in agg.items():
        rewards = sorted([t["reward"] for t in tt])
        best_trial = max(tt, key=lambda t: t["reward"])
        mean_r = sum(rewards) / len(rewards)
        std_r = stdev(rewards) if len(rewards) > 1 else 0.0
        cv = std_r / mean_r if mean_r > 0 else 0.0  # coefficient of variation
        task_model_agg[(task, model)] = {
            "median": median(rewards),
            "best": max(rewards),
            "worst": min(rewards),
            "mean": mean_r,
            "std": std_r,
            "cv": cv,
            "n": len(rewards),
            "rewards": rewards,
            "total_cost": sum(t["cost_usd"] for t in tt),
            "avg_duration": sum(t["duration_sec"] for t in tt) / len(tt),
            "avg_steps": sum(t["steps"] for t in tt) / len(tt),
            "avg_tokens": sum(t["tokens_total"] for t in tt) / len(tt),
            "best_trial": best_trial,
            "trials": sorted(tt, key=lambda t: -t["reward"]),
        }

    # Per-task winners (by median and by best); ties → all tied models count
    median_wins_by_model = defaultdict(int)
    best_wins_by_model = defaultdict(int)
    for task in tasks:
        entries = [(m, task_model_agg[(task, m)]) for m in models if (task, m) in task_model_agg]
        if not entries: continue
        top_med = max(a["median"] for _, a in entries)
        top_best = max(a["best"] for _, a in entries)
        if top_med > 0:
            for m, a in entries:
                if a["median"] == top_med: median_wins_by_model[m] += 1
        if top_best > 0:
            for m, a in entries:
                if a["best"] == top_best: best_wins_by_model[m] += 1

    model_stats = {}
    for model in models:
        mt = [t for t in trials if t["model"] == model]
        task_medians = []
        task_bests = []
        for task in tasks:
            key = (task, model)
            if key in task_model_agg:
                task_medians.append(task_model_agg[key]["median"])
                task_bests.append(task_model_agg[key]["best"])
        model_stats[model] = {
            "n_trials": len(mt),
            "n_tasks": len(task_medians),
            "peak_median": max(task_medians) if task_medians else 0,
            "peak_best": max(task_bests) if task_bests else 0,
            "best_median_wins": median_wins_by_model.get(model, 0),
            "best_speed_wins": best_wins_by_model.get(model, 0),
            "geomean": geomean([max(m, 0.01) for m in task_medians]) if task_medians else 0,
            "arith_mean": sum(task_medians) / len(task_medians) if task_medians else 0,
            "wins_1x": sum(1 for m in task_medians if m > 1.0),
            "wins_2x": sum(1 for m in task_medians if m > 2.0),
            "wins_5x": sum(1 for m in task_medians if m > 5.0),
            "total_cost": sum(t["cost_usd"] for t in mt),
            "avg_cost": sum(t["cost_usd"] for t in mt) / len(mt) if mt else 0,
            "avg_duration": sum(t["duration_sec"] for t in mt) / len(mt) if mt else 0,
            "avg_tokens": sum(t["tokens_total"] for t in mt) / len(mt) if mt else 0,
            "avg_steps": sum(t["steps"] for t in mt) / len(mt) if mt else 0,
            "errors": sum(1 for t in mt if t["error"]),
        }

    html = render(trials, tasks, models, model_stats, task_model_agg)
    Path(OUTPUT).write_text(html)
    print(f"Wrote {OUTPUT} ({len(trials)} trials, {len(models)} models, {len(tasks)} tasks)")


def rc(val):
    """Reward color: returns (bg, fg)."""
    if val is None: return "#1c2028", "#484f58"
    if val == 0: return "#3d1214", "#f85149"
    if val < 1.0: return "#3b2607", "#f0883e"
    if val < 1.1: return "#1c2028", "#8b949e"
    if val < 2.0: return "#0c2d6b", "#58a6ff"
    if val < 5.0: return "#0d3117", "#3fb950"
    if val < 50: return "#0d3117", "#39d353"
    return "#3b2f04", "#f0e68c"


def render(trials, tasks, models, model_stats, task_model_agg):
    sorted_models = sorted(models, key=lambda m: -model_stats[m]["geomean"])
    short = lambda m: m.split("/")[-1]
    short_task = lambda t: t.replace("perf-ninja-", "").replace("liang/", "")

    total_cost = sum(t["cost_usd"] for t in trials)
    total_tokens = sum(t["tokens_total"] for t in trials)

    # === LEADERBOARD TABLE ===
    rank_colors = ["#f0e68c", "#c0c0c0", "#cd7f32"] + ["#58a6ff"] * 5 + ["#8b949e"] * 20

    # Compute best values per column for bold highlighting
    best_geomean   = max((model_stats[m]["geomean"]       for m in sorted_models), default=0)
    best_peak_med  = max((model_stats[m]["best_median_wins"] for m in sorted_models), default=0)
    best_peak_best = max((model_stats[m]["best_speed_wins"]  for m in sorted_models), default=0)
    best_wins_1x   = max((model_stats[m]["wins_1x"]       for m in sorted_models), default=0)
    best_wins_2x   = max((model_stats[m]["wins_2x"]       for m in sorted_models), default=0)
    best_wins_5x   = max((model_stats[m]["wins_5x"]       for m in sorted_models), default=0)
    best_cost      = min((model_stats[m]["total_cost"]     for m in sorted_models), default=0)
    best_duration  = min((model_stats[m]["avg_duration"]   for m in sorted_models), default=0)
    best_steps     = min((model_stats[m]["avg_steps"]      for m in sorted_models), default=0)
    best_tokens    = min((model_stats[m]["avg_tokens"]     for m in sorted_models), default=0)

    lb_rows = ""
    lb_expand_idx = 0
    for i, model in enumerate(sorted_models):
        s = model_stats[model]
        accent = rank_colors[min(i, len(rank_colors) - 1)]

        def cell(val, best, fmt, higher_is_better=True, is_cost=False, is_error=False):
            """Return a <td> string, bolded+highlighted if val equals the best."""
            is_best = (val == best)
            bold = ' lb-best' if is_best else ''
            if is_error:
                color = f"color:{'var(--red)' if val else 'var(--green)'}"
                return f'<td class="num{bold}" style="{color}">{val}</td>'
            return f'<td class="num{bold}">{fmt(val)}</td>'

        geomean_cls  = ' lb-best' if s['geomean']      == best_geomean  else ''
        pmed_cls     = ' lb-best' if s['best_median_wins'] == best_peak_med  else ''
        pbest_cls    = ' lb-best' if s['best_speed_wins']  == best_peak_best else ''
        wins1_cls    = ' lb-best' if s['wins_1x']       == best_wins_1x  else ''
        wins2_cls    = ' lb-best' if s['wins_2x']       == best_wins_2x  else ''
        wins5_cls    = ' lb-best' if s['wins_5x']       == best_wins_5x  else ''
        cost_cls     = ' lb-best' if s['total_cost']    == best_cost     else ''
        dur_cls      = ' lb-best' if s['avg_duration']  == best_duration else ''
        steps_cls    = ' lb-best' if s['avg_steps']     == best_steps    else ''
        tokens_cls   = ' lb-best' if s['avg_tokens']    == best_tokens   else ''
        err_color    = "color:var(--red)" if s['errors'] else "color:var(--green)"

        # Build per-task breakdown for expansion
        lb_expand_id = f"lb-expand-{lb_expand_idx}"
        task_rows = ""
        for task in tasks:
            a = task_model_agg.get((task, model))
            if not a: continue
            bg, fg = rc(a["median"])
            st = short_task(task)
            trial_pills = ""
            for ti, t in enumerate(a["trials"]):
                tbg, tfg = rc(t["reward"])
                code_parts = []
                for fname, content in t.get("solution_files", {}).items():
                    code_parts.append(f"// ─── {fname} ───\n{content}")
                code_escaped = html_mod.escape("\n".join(code_parts)) if code_parts else ""
                code_id = f"lbcode-{lb_expand_idx}-{task}-{ti}".replace("/", "_").replace(" ", "_")
                btn = f"""<button class="code-btn-sm" onclick="event.stopPropagation();toggleCode('{code_id}')">{t['reward']:.2f}x</button>""" if code_escaped else f"""<span class="trial-pill-sm" style="background:{tbg};color:{tfg}">{t['reward']:.2f}x</span>"""
                trial_pills += btn
            # Code blocks for each trial (hidden by default)
            code_blocks = ""
            for ti, t in enumerate(a["trials"]):
                code_parts = []
                for fname, content in t.get("solution_files", {}).items():
                    code_parts.append(f"// ─── {fname} ───\n{content}")
                if not code_parts: continue
                code_escaped = html_mod.escape("\n".join(code_parts))
                code_id = f"lbcode-{lb_expand_idx}-{task}-{ti}".replace("/", "_").replace(" ", "_")
                code_blocks += f"""<div id="{code_id}" class="trial-code-wrap" style="display:none"><div class="code-hdr">Trial {ti+1} · {t['reward']:.4f}x · {t['duration_sec']:.0f}s · {t['steps']} steps · ${t['cost_usd']:.3f}</div><pre class="code-block">{code_escaped}</pre></div>"""
            task_rows += f"""<tr class="lb-task-row">
                <td class="lb-task-name">{st}</td>
                <td style="background:{bg};color:{fg};font-weight:700;text-align:right;border-radius:4px">{a['median']:.2f}x</td>
                <td class="num">{a['mean']:.2f}x</td>
                <td class="num">{a['best']:.2f}x</td>
                <td class="num">{a['worst']:.2f}x</td>
                <td class="lb-trials-cell">{trial_pills}</td>
            </tr><tr><td colspan="6" class="lb-code-td">{code_blocks}</td></tr>"""

        lb_rows += f"""<tr class="lb-row clickable" onclick="toggleCode('{lb_expand_id}')">
            <td class="lb-rank" style="color:{accent}">#{i+1}</td>
            <td class="lb-model-cell"><span class="lb-model">{short(model)}</span><br><span class="lb-provider">{model}</span></td>
            <td class="num{geomean_cls}" style="color:{accent}">{s['geomean']:.3f}x</td>
            <td class="num{pmed_cls}">{s['best_median_wins']}/{s['n_tasks']}</td>
            <td class="num{pbest_cls}">{s['best_speed_wins']}/{s['n_tasks']}</td>
            <td class="num{wins1_cls}">{s['wins_1x']}/{s['n_tasks']}</td>
            <td class="num{wins2_cls}">{s['wins_2x']}/{s['n_tasks']}</td>
            <td class="num{wins5_cls}">{s['wins_5x']}/{s['n_tasks']}</td>
            <td class="num{cost_cls}">${s['total_cost']:.2f}</td>
            <td class="num{dur_cls}">{s['avg_duration']:.0f}s</td>
            <td class="num{steps_cls}">{s['avg_steps']:.0f}</td>
            <td class="num{tokens_cls}">{s['avg_tokens']:,.0f}</td>
            <td class="num">{s['n_trials']}</td>
            <td class="num" style="{err_color}">{s['errors']}</td>
            <td class="expand-indicator">&#x25BC;</td>
        </tr>
        <tr class="lb-expand-row" id="{lb_expand_id}" style="display:none"><td colspan="15" class="lb-expand-td">
            <div class="lb-expand-container">
                <table class="lb-task-table">
                    <thead><tr><th>Task</th><th>Median</th><th>Mean</th><th>Best</th><th>Worst</th><th>Trials (click for code)</th></tr></thead>
                    <tbody>{task_rows}</tbody>
                </table>
            </div>
        </td></tr>"""
        lb_expand_idx += 1

    # Precompute (task, model) -> expand_id for heatmap cross-linking
    _idx = 0
    expand_id_map: dict = {}
    for _t in tasks:
        for _m in sorted_models:
            if (_t, _m) in task_model_agg:
                expand_id_map[(_t, _m)] = f"expand-{_idx}"
                _idx += 1

    # === HEATMAP ===
    hm_headers = "".join(f"<th class='hm-model'>{short(m)}</th>" for m in sorted_models)
    hm_rows = ""
    for task in tasks:
        top_median = max((task_model_agg[(task, m)]["median"] for m in sorted_models if (task, m) in task_model_agg), default=0.0)
        top_best = max((task_model_agg[(task, m)]["best"] for m in sorted_models if (task, m) in task_model_agg), default=0.0)
        cells = ""
        for model in sorted_models:
            key = (task, model)
            a = task_model_agg.get(key)
            if not a:
                cells += "<td class='hm-cell' style='background:#1c2028;color:#484f58'>—</td>"
                continue
            val = a["median"]
            bg, fg = rc(val)
            label = "FAIL" if val == 0 else f"{val:.0f}x" if val > 100 else f"{val:.2f}x"
            all_r = " / ".join(f"{r:.2f}x" for r in a["rewards"])
            tooltip = f"median {a['median']:.2f}x &middot; mean {a['mean']:.2f}x &middot; best {a['best']:.2f}x &middot; worst {a['worst']:.2f}x&#10;trials: {all_r} &middot; &plusmn;{a['std']:.2f} ({a['cv']*100:.0f}%CV)"
            is_median_best = val > 0 and val == top_median
            is_best_best = a["best"] > 0 and a["best"] == top_best
            eid = expand_id_map.get(key, "")
            best_val = a["best"]
            best_label = "FAIL" if best_val == 0 else f"{best_val:.0f}x" if best_val > 100 else f"{best_val:.2f}x"
            bbg, bfg = rc(best_val)
            data_attrs = (
                f"data-median-best='{1 if is_median_best else 0}' data-best-best='{1 if is_best_best else 0}' "
                f"data-expand='{eid}' "
                f"data-median-label='{label}' data-best-label='{best_label}' "
                f"data-median-bg='{bg}' data-median-fg='{fg}' "
                f"data-best-bg='{bbg}' data-best-fg='{bfg}'"
            )
            onclick = f"onclick=\"openFromHeatmap('{eid}')\"" if eid else ""
            cells += f"""<td class='hm-cell tooltip-wrap hm-clickable' {data_attrs} {onclick} style='background:{bg};color:{fg}'><span class='hm-label'>{label}</span><span class='hm-crown'></span><div class="tooltip">{tooltip}</div></td>"""
        hm_rows += f"<tr><td class='hm-task'>{short_task(task)}</td>{cells}</tr>"

    # === TASK DETAIL VIEW (grouped by task+model, with all trials + code) ===
    task_detail_rows = ""
    detail_idx = 0
    for task in tasks:
        for model in sorted_models:
            key = (task, model)
            a = task_model_agg.get(key)
            if not a:
                continue
            st = short_task(task)
            sm = short(model)
            bg, fg = rc(a["median"])

            # Variance display
            cv_pct = a["cv"] * 100
            cv_class = "cv-low" if cv_pct < 10 else "cv-mid" if cv_pct < 30 else "cv-high"
            std_str = f"{a['std']:.2f}" if a["std"] < 100 else f"{a['std']:.0f}"

            # Build expandable section with all trials + code
            expand_id = f"expand-{detail_idx}"
            trials_detail = ""
            for ti, t in enumerate(a["trials"]):
                tbg, tfg = rc(t["reward"])
                # Code for this trial
                code_parts = []
                for fname, content in t.get("solution_files", {}).items():
                    code_parts.append(f"// ─── {fname} ───\n{content}")
                code_escaped = html_mod.escape("\n".join(code_parts)) if code_parts else ""
                code_id = f"code-{detail_idx}-{ti}"
                code_btn = f"""<button class="code-btn" onclick="event.stopPropagation();toggleCode('{code_id}')">View Code</button>""" if code_escaped else ""
                code_block = f"""<div class="trial-code-wrap" id="{code_id}" style="display:none">
                    <pre class="code-block">{code_escaped}</pre></div>""" if code_escaped else ""

                trials_detail += f"""
                <div class="trial-detail-row">
                    <div class="trial-detail-header">
                        <span class="trial-num">Trial {ti+1}</span>
                        <span class="trial-reward-big" style="background:{tbg};color:{tfg}">{t['reward']:.4f}x</span>
                        <span class="trial-meta">{t['duration_sec']:.0f}s &middot; {t['steps']} steps &middot; {t['tokens_total']:,} tokens &middot; ${t['cost_usd']:.3f}</span>
                        <span class="trial-tid">{t['trial_id'][:35]}</span>
                        {code_btn}
                    </div>
                    {code_block}
                </div>"""

            expand_section = f"""<tr class="expand-row" id="{expand_id}" style="display:none">
                <td colspan="10">
                    <div class="expand-container">{trials_detail}</div>
                </td></tr>"""

            task_detail_rows += f"""<tr class="detail-row clickable" onclick="toggleCode('{expand_id}')">
                <td class="task-cell">{st}</td>
                <td>{sm}</td>
                <td style="background:{bg};color:{fg};font-weight:700;text-align:right;border-radius:4px">{a['median']:.2f}x</td>
                <td class="num">{a['mean']:.2f}x</td>
                <td class="num">{a['best']:.2f}x</td>
                <td class="num">{a['worst']:.2f}x</td>
                <td class="num {cv_class}">&plusmn;{std_str} <span class="cv-label">({cv_pct:.0f}%CV)</span></td>
                <td class="num">{a['avg_duration']:.0f}s</td>
                <td class="num">${a['total_cost']:.3f}</td>
                <td class="expand-indicator">&#x25BC;</td>
            </tr>{expand_section}"""
            detail_idx += 1

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>perf-bench results</title>
<style>
:root {{
    --bg-0: #0a0e14; --bg-1: #0d1117; --bg-2: #161b22; --bg-3: #21262d;
    --border: #30363d; --text-0: #f0f6fc; --text-1: #c9d1d9; --text-2: #8b949e; --text-3: #484f58;
    --blue: #58a6ff; --green: #3fb950; --red: #f85149; --orange: #f0883e; --yellow: #f0e68c;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
       background: var(--bg-0); color: var(--text-1); line-height: 1.5; }}
.container {{ max-width: 1500px; margin: 0 auto; padding: 32px 24px; }}

.header {{ margin-bottom: 40px; }}
.header h1 {{ font-size: 32px; color: var(--text-0); font-weight: 800; letter-spacing: -1px; }}
.header .meta {{ color: var(--text-2); font-size: 14px; margin-top: 8px; display: flex; gap: 20px; flex-wrap: wrap; }}
.pill {{ background: var(--bg-2); padding: 2px 10px; border-radius: 12px; font-weight: 600; color: var(--text-1); }}

.tabs {{ display: flex; gap: 2px; margin-bottom: 32px; background: var(--bg-2); border-radius: 10px; padding: 4px; width: fit-content; }}
.tab {{ padding: 8px 20px; border-radius: 8px; cursor: pointer; color: var(--text-2); font-size: 14px; font-weight: 500; transition: all 0.15s; user-select: none; }}
.tab:hover {{ color: var(--text-1); background: var(--bg-3); }}
.tab.active {{ background: var(--blue); color: #fff; }}
.tab-content {{ display: none; }}
.tab-content.active {{ display: block; animation: fadeIn 0.2s ease; }}
@keyframes fadeIn {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}

/* (card CSS removed — leaderboard is now a table) */

/* Heatmap */
.heatmap-wrap {{ overflow-x: auto; border-radius: 8px; border: 1px solid var(--border); }}
table.heatmap {{ border-collapse: separate; border-spacing: 2px; font-size: 13px; margin: 4px; }}
.heatmap th {{ background: var(--bg-2); color: var(--text-2); padding: 10px 10px; font-weight: 600; font-size: 11px;
              text-transform: uppercase; letter-spacing: 0.3px; white-space: nowrap; position: sticky; top: 0; z-index: 1; }}
.hm-task {{ font-family: 'JetBrains Mono', monospace; font-size: 12px; white-space: nowrap; padding: 8px 14px;
            background: var(--bg-1); color: var(--text-1); position: sticky; left: 0; z-index: 1; font-weight: 500; }}
.hm-cell {{ padding: 8px 12px; text-align: center; font-weight: 700; font-size: 12px; border-radius: 4px; white-space: nowrap;
            cursor: default; transition: transform 0.1s; position: relative; }}
.hm-cell:hover {{ transform: scale(1.05); z-index: 10; }}
.hm-cell.hm-best {{ box-shadow: inset 0 0 0 2px #f2cc60; font-weight: 800; }}
.hm-cell.hm-clickable {{ cursor: pointer; }}
.hm-cell.hm-best .hm-crown::before {{ content: " 👑"; }}
.crown-toggle {{ background: var(--bg-2); border: 1px solid var(--border); color: var(--text-2); padding: 4px 10px; border-radius: 4px; cursor: pointer; font-size: 12px; }}
.crown-toggle.active {{ background: var(--blue); color: #fff; border-color: var(--blue); }}
.tooltip-wrap {{ position: relative; }}
.tooltip {{ display: none; position: absolute; bottom: calc(100% + 8px); left: 50%; transform: translateX(-50%);
           background: var(--bg-0); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px;
           font-size: 12px; font-weight: 400; color: var(--text-1); white-space: nowrap; z-index: 100;
           box-shadow: 0 8px 24px rgba(0,0,0,0.4); pointer-events: none; line-height: 1.8; text-align: left; }}
.tooltip::after {{ content: ''; position: absolute; top: 100%; left: 50%; transform: translateX(-50%);
                  border: 6px solid transparent; border-top-color: var(--border); }}
.tooltip-wrap:hover .tooltip {{ display: block; }}
.legend {{ display: flex; gap: 16px; margin-bottom: 16px; font-size: 12px; flex-wrap: wrap; color: var(--text-2); }}
.legend-item {{ display: flex; align-items: center; gap: 6px; }}
.legend-dot {{ width: 14px; height: 14px; border-radius: 3px; }}

/* Detail table */
.controls {{ display: flex; gap: 12px; margin-bottom: 16px; align-items: center; }}
.search-box {{ background: var(--bg-1); border: 1px solid var(--border); color: var(--text-1);
              padding: 10px 16px; border-radius: 8px; width: 360px; font-size: 14px; outline: none; }}
.search-box:focus {{ border-color: var(--blue); box-shadow: 0 0 0 3px rgba(88,166,255,0.15); }}
.detail-table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
.detail-table thead th {{ background: var(--bg-2); color: var(--text-2); padding: 12px 12px; text-align: left;
                          font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;
                          border-bottom: 2px solid var(--border); position: sticky; top: 0; z-index: 1; cursor: pointer; }}
.detail-table thead th:hover {{ color: var(--text-1); }}
.detail-table td {{ padding: 10px 12px; border-bottom: 1px solid var(--bg-3); }}
.detail-row {{ transition: background 0.1s; }}
.detail-row:hover {{ background: var(--bg-2); }}
.detail-row.clickable {{ cursor: pointer; }}
.task-cell {{ font-family: 'JetBrains Mono', monospace; font-size: 12px; white-space: nowrap; font-weight: 500; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; color: var(--text-2); }}
.trials-col {{ white-space: nowrap; }}
.trial-pill {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600;
              font-variant-numeric: tabular-nums; margin-right: 4px; }}
.code-indicator {{ color: var(--blue); font-family: monospace; font-weight: 700; font-size: 13px; text-align: center; }}
.code-row td {{ padding: 0; }}
.code-container {{ margin: 0 12px 12px; }}
.code-header {{ background: var(--bg-2); padding: 8px 16px; border-radius: 8px 8px 0 0; border: 1px solid var(--border);
               border-bottom: none; font-size: 12px; color: var(--text-2); font-family: monospace; }}
.code-block {{ background: var(--bg-1); color: #e6edf3; padding: 16px 20px;
              font-family: 'JetBrains Mono', 'Fira Code', monospace; font-size: 12px; line-height: 1.6;
              overflow-x: auto; border-radius: 8px; border: 1px solid var(--border);
              max-height: 600px; overflow-y: auto; white-space: pre; tab-size: 4; margin: 0; }}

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
.lb-row.clickable {{ cursor: pointer; }}
.lb-expand-row td.lb-expand-td {{ padding: 0; background: var(--bg-0); }}
.lb-expand-container {{ padding: 12px 24px 20px; }}
.lb-task-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
.lb-task-table thead th {{ background: var(--bg-2); color: var(--text-2); padding: 8px 10px; text-align: right;
                           font-weight: 600; font-size: 10px; text-transform: uppercase; letter-spacing: 0.5px;
                           border-bottom: 1px solid var(--border); }}
.lb-task-table thead th:first-child {{ text-align: left; }}
.lb-task-table thead th:last-child {{ text-align: left; }}
.lb-task-table td {{ padding: 6px 10px; border-bottom: 1px solid var(--bg-3); }}
.lb-task-name {{ font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text-1); font-weight: 500; white-space: nowrap; }}
.lb-trials-cell {{ display: flex; gap: 4px; flex-wrap: wrap; }}
.code-btn-sm {{ background: var(--bg-3); border: 1px solid var(--border); color: var(--blue); padding: 2px 8px;
                border-radius: 4px; font-size: 11px; font-weight: 700; cursor: pointer; font-family: monospace;
                font-variant-numeric: tabular-nums; }}
.code-btn-sm:hover {{ background: var(--blue); color: #fff; }}
.trial-pill-sm {{ padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums; }}
.lb-code-td {{ padding: 0 !important; border: none !important; }}
.code-hdr {{ background: var(--bg-2); padding: 6px 14px; font-size: 11px; color: var(--text-2);
             font-family: monospace; border-left: 3px solid var(--blue); }}
</style>
</head>
<body>
<div class="container">

<div class="header">
    <h1>perf-bench</h1>
    <div class="meta">
        <span><span class="pill">{len(trials)}</span> trials</span>
        <span><span class="pill">{len(models)}</span> models</span>
        <span><span class="pill">{len(tasks)}</span> tasks</span>
        <span><span class="pill">3</span> attempts/task</span>
        <span><span class="pill">${total_cost:.2f}</span> total cost</span>
        <span><span class="pill">{total_tokens:,}</span> tokens</span>
    </div>
</div>

<div class="tabs">
    <div class="tab active" onclick="showTab('leaderboard',this)">Leaderboard</div>
    <div class="tab" onclick="showTab('heatmap',this)">Heatmap</div>
    <div class="tab" onclick="showTab('details',this)">Tasks &amp; Code</div>
</div>

<div id="leaderboard" class="tab-content active">
    <table class="lb-table" id="lb-table">
        <thead><tr>
            <th onclick="sortLeaderboard(0)">Rank</th>
            <th onclick="sortLeaderboard(1)" style="text-align:left">Model</th>
            <th onclick="sortLeaderboard(2)">Geomean Speedup</th>
            <th onclick="sortLeaderboard(3)" title="Tasks where this model had the top median">#1 Median</th>
            <th onclick="sortLeaderboard(4)" title="Tasks where this model had the fastest single trial">#1 Speed</th>
            <th onclick="sortLeaderboard(5)">Wins &gt;1x</th>
            <th onclick="sortLeaderboard(6)">Wins &gt;2x</th>
            <th onclick="sortLeaderboard(7)">Wins &gt;5x</th>
            <th onclick="sortLeaderboard(8)">Total Cost</th>
            <th onclick="sortLeaderboard(9)">Avg Time</th>
            <th onclick="sortLeaderboard(10)">Avg Steps</th>
            <th onclick="sortLeaderboard(11)">Avg Tokens</th>
            <th onclick="sortLeaderboard(12)">Trials</th>
            <th onclick="sortLeaderboard(13)">Errors</th>
            <th></th>
        </tr></thead>
        <tbody>{lb_rows}</tbody>
    </table>
</div>

<div id="heatmap" class="tab-content">
    <div class="legend">
        <div class="legend-item"><div class="legend-dot" style="background:#3d1214"></div> Failed</div>
        <div class="legend-item"><div class="legend-dot" style="background:#3b2607"></div> Regression</div>
        <div class="legend-item"><div class="legend-dot" style="background:#1c2028"></div> Noise (1.0-1.1x)</div>
        <div class="legend-item"><div class="legend-dot" style="background:#0c2d6b"></div> 1.1-2x</div>
        <div class="legend-item"><div class="legend-dot" style="background:#0d3117"></div> 2-50x</div>
        <div class="legend-item"><div class="legend-dot" style="background:#3b2f04"></div> &gt;50x</div>
    </div>
    <p style="color:var(--text-2);font-size:12px;margin-bottom:12px">Values show <strong>median</strong> across 3 attempts. Hover for details.</p>
    <div style="margin-bottom:12px;display:flex;gap:6px;align-items:center;font-size:12px;color:var(--text-2)">
        <span>Crown winner by:</span>
        <button id="crown-median-btn" class="crown-toggle active" onclick="setCrownMode('median')">Median</button>
        <button id="crown-best-btn" class="crown-toggle" onclick="setCrownMode('best')">Best trial</button>
    </div>
    <div class="heatmap-wrap">
        <table class="heatmap">
            <tr><th class="hm-task">Task</th>{hm_headers}</tr>
            {hm_rows}
        </table>
    </div>
</div>

<div id="details" class="tab-content">
    <p style="color:var(--text-2);font-size:13px;margin-bottom:16px">Grouped by task + model. Click any row to expand all 3 trials with individual results, tokens, cost, and solution code.</p>
    <div class="controls">
        <input type="text" class="search-box" id="filter" placeholder="Filter by task or model..." oninput="filterRows()">
    </div>
    <table class="detail-table" id="detail-table">
        <thead><tr>
            <th onclick="sortTable(0)">Task</th>
            <th onclick="sortTable(1)">Model</th>
            <th onclick="sortTable(2)">Median</th>
            <th onclick="sortTable(3)">Mean</th>
            <th onclick="sortTable(4)">Best</th>
            <th onclick="sortTable(5)">Worst</th>
            <th onclick="sortTable(6)">Variance</th>
            <th onclick="sortTable(7)">Avg Time</th>
            <th onclick="sortTable(8)">Cost</th>
            <th></th>
        </tr></thead>
        <tbody>{task_detail_rows}</tbody>
    </table>
</div>

</div>
<script>
function openFromHeatmap(expandId) {{
    if (!expandId) return;
    // switch to details tab
    document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(e => e.classList.remove('active'));
    document.getElementById('details').classList.add('active');
    document.querySelectorAll('.tab').forEach(t => {{ if (t.textContent.trim() === 'Details') t.classList.add('active'); }});
    const row = document.getElementById(expandId);
    if (!row) return;
    row.style.display = '';
    // auto-open code blocks within
    row.querySelectorAll('.trial-code-wrap').forEach(c => c.style.display = '');
    row.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
    row.style.transition = 'background 0.3s';
    const prev = row.style.background;
    row.style.background = 'rgba(88,166,255,0.15)';
    setTimeout(() => {{ row.style.background = prev; }}, 1200);
}}
function setCrownMode(mode) {{
    document.getElementById('crown-median-btn').classList.toggle('active', mode==='median');
    document.getElementById('crown-best-btn').classList.toggle('active', mode==='best');
    const crownAttr = mode === 'median' ? 'data-median-best' : 'data-best-best';
    const labelAttr = mode === 'median' ? 'data-median-label' : 'data-best-label';
    const bgAttr = mode === 'median' ? 'data-median-bg' : 'data-best-bg';
    const fgAttr = mode === 'median' ? 'data-median-fg' : 'data-best-fg';
    document.querySelectorAll('.hm-cell').forEach(c => {{
        c.classList.toggle('hm-best', c.getAttribute(crownAttr) === '1');
        const lbl = c.getAttribute(labelAttr);
        if (lbl !== null) {{
            const lblEl = c.querySelector('.hm-label');
            if (lblEl) lblEl.textContent = lbl;
            const bg = c.getAttribute(bgAttr), fg = c.getAttribute(fgAttr);
            if (bg) c.style.background = bg;
            if (fg) c.style.color = fg;
        }}
    }});
}}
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
function filterRows() {{
    const q = document.getElementById('filter').value.toLowerCase();
    document.querySelectorAll('#detail-table tbody tr.detail-row').forEach(row => {{
        const match = row.textContent.toLowerCase().includes(q);
        row.style.display = match ? '' : 'none';
        const next = row.nextElementSibling;
        if (next && next.classList.contains('code-row')) next.style.display = 'none';
    }});
}}
let lbSortDir = {{}};
function sortLeaderboard(col) {{
    lbSortDir[col] = !(lbSortDir[col] || false);
    const table = document.getElementById('lb-table');
    const tbody = table.querySelector('tbody');
    const ths = table.querySelectorAll('thead th');
    ths.forEach((th, i) => {{ th.classList.remove('sort-asc','sort-desc'); if (i===col) th.classList.add(lbSortDir[col]?'sort-asc':'sort-desc'); }});
    const rows = Array.from(tbody.querySelectorAll('tr.lb-row'));
    const pairs = rows.map(r => [r, r.nextElementSibling?.classList.contains('lb-expand-row') ? r.nextElementSibling : null]);
    pairs.sort((a, b) => {{
        let va = a[0].cells[col]?.textContent.trim() || '';
        let vb = b[0].cells[col]?.textContent.trim() || '';
        const na = parseFloat(va.replace(/[^0-9.-]/g, ''));
        const nb = parseFloat(vb.replace(/[^0-9.-]/g, ''));
        if (!isNaN(na) && !isNaN(nb)) return lbSortDir[col] ? na - nb : nb - na;
        return lbSortDir[col] ? va.localeCompare(vb) : vb.localeCompare(va);
    }});
    pairs.forEach(([row, exp]) => {{ tbody.appendChild(row); if (exp) tbody.appendChild(exp); }});
}}
let sortDir = {{}};
function sortTable(col) {{
    sortDir[col] = !(sortDir[col] || false);
    const tbody = document.querySelector('#detail-table tbody');
    const rows = Array.from(tbody.querySelectorAll('tr.detail-row'));
    const pairs = rows.map(r => [r, r.nextElementSibling?.classList.contains('code-row') ? r.nextElementSibling : null]);
    pairs.sort((a, b) => {{
        let va = a[0].cells[col]?.textContent.trim() || '';
        let vb = b[0].cells[col]?.textContent.trim() || '';
        const na = parseFloat(va.replace(/[^0-9.-]/g, ''));
        const nb = parseFloat(vb.replace(/[^0-9.-]/g, ''));
        if (!isNaN(na) && !isNaN(nb)) return sortDir[col] ? na - nb : nb - na;
        return sortDir[col] ? va.localeCompare(vb) : vb.localeCompare(va);
    }});
    pairs.forEach(([row, code]) => {{ tbody.appendChild(row); if (code) tbody.appendChild(code); }});
}}
setCrownMode('median');
</script>
</body></html>"""


if __name__ == "__main__":
    main()
