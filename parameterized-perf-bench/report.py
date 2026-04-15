#!/usr/bin/env python3
"""Generate an HTML report showing agent thought process and code for a trial."""

import json
import sys
from pathlib import Path


def extract_trial(trial_dir: Path) -> dict:
    traj_path = trial_dir / "agent" / "trajectory.json"
    traj = json.loads(traj_path.read_text())
    steps = traj.get("steps", [])

    reward_path = trial_dir / "verifier" / "reward.txt"
    reward = float(reward_path.read_text().strip()) if reward_path.is_file() else None

    result_path = trial_dir / "result.json"
    result = json.loads(result_path.read_text()) if result_path.is_file() else {}
    ar = result.get("agent_result", {}) or {}
    cost = ar.get("cost_usd")

    # Extract per-step data
    parsed_steps = []
    for s in steps:
        step = {
            "id": s.get("step_id", "?"),
            "source": s.get("source", "?"),
            "message": s.get("message", ""),
            "commands": [],
            "observations": [],
        }
        for tc in s.get("tool_calls", []):
            args = tc.get("arguments", {}) or {}
            ks = args.get("keystrokes", "")
            if ks:
                step["commands"].append(ks)
        obs = s.get("observation", {}) or {}
        for r in obs.get("results", []):
            content = r.get("content", "")
            if content:
                step["observations"].append(content)
        parsed_steps.append(step)

    return {
        "trial_dir": str(trial_dir),
        "reward": reward,
        "cost": cost,
        "n_steps": len(steps),
        "steps": parsed_steps,
    }


def escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def generate_report(trial_data: dict, title: str) -> str:
    steps_html = ""
    for s in trial_data["steps"]:
        if s["source"] == "user" and s["id"] == 1:
            # Skip the system prompt — too long
            steps_html += f"""
            <div class="step step-system">
                <div class="step-header">Step {s['id']} — System Prompt (collapsed)</div>
                <details><summary>Show full system prompt ({len(s['message'])} chars)</summary>
                <pre class="prompt">{escape(s['message'])}</pre>
                </details>
            </div>"""
            continue

        if s["source"] != "agent":
            continue

        # Parse analysis and plan from message
        msg = s["message"]
        analysis = ""
        plan = ""
        if "Analysis:" in msg:
            parts = msg.split("Plan:", 1)
            analysis = parts[0].replace("Analysis:", "", 1).strip()
            if len(parts) > 1:
                plan = parts[1].strip()
        else:
            analysis = msg

        # Format commands
        cmds_html = ""
        for cmd in s["commands"]:
            # Detect if it's a file write (cat > ...) or a shell command
            if "cat >" in cmd and ("EOF" in cmd or "ENDOFFILE" in cmd):
                # Extract filename and content
                lines = cmd.strip().split("\n")
                header = lines[0] if lines else ""
                content = "\n".join(lines[1:])
                # Remove trailing EOF marker
                for marker in ["EOF", "ENDOFFILE", "CPPEOF"]:
                    if content.rstrip().endswith(marker):
                        content = content.rstrip()[:-len(marker)].rstrip()
                        break
                cmds_html += f"""<div class="file-write">
                    <div class="file-label">{escape(header.split("<<")[0].strip().replace("cat > ", ""))}</div>
                    <pre class="code">{escape(content)}</pre>
                </div>"""
            else:
                cmd_clean = cmd.strip().rstrip("\\n")
                if cmd_clean:
                    cmds_html += f'<div class="command"><code>$ {escape(cmd_clean)}</code></div>'

        # Format observations (truncated)
        obs_html = ""
        for ob in s.get("observations", []):
            if len(ob) > 1000:
                ob = ob[:1000] + "\n... (truncated)"
            obs_html += f'<pre class="output">{escape(ob)}</pre>'

        steps_html += f"""
        <div class="step">
            <div class="step-header">Step {s['id']}</div>
            <div class="thinking">
                <div class="analysis">{escape(analysis)}</div>
                {"<div class='plan'><strong>Plan:</strong> " + escape(plan) + "</div>" if plan else ""}
            </div>
            {cmds_html}
            {obs_html}
        </div>"""

    reward = trial_data["reward"]
    cost = trial_data["cost"]
    n_steps = trial_data["n_steps"]

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: #0d1117; color: #c9d1d9; padding: 24px; max-width: 900px; margin: 0 auto;
  }}
  h1 {{ color: #f0f6fc; margin-bottom: 4px; font-size: 22px; }}
  .subtitle {{ color: #8b949e; margin-bottom: 24px; font-size: 14px; }}
  .summary {{
    background: #161b22; border: 1px solid #21262d; border-radius: 8px;
    padding: 16px; margin-bottom: 24px; display: flex; gap: 32px;
  }}
  .stat {{ text-align: center; }}
  .stat-value {{ font-size: 28px; font-weight: 700; color: #3fb950; }}
  .stat-label {{ font-size: 12px; color: #8b949e; margin-top: 2px; }}
  .step {{
    background: #161b22; border: 1px solid #21262d; border-radius: 8px;
    padding: 16px; margin-bottom: 12px;
  }}
  .step-system {{ opacity: 0.5; }}
  .step-header {{
    font-size: 12px; font-weight: 600; color: #8b949e;
    text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 8px;
  }}
  .thinking {{
    background: #1c2128; border-radius: 6px; padding: 12px; margin-bottom: 10px;
    font-size: 14px; line-height: 1.6;
  }}
  .analysis {{ color: #c9d1d9; }}
  .plan {{ color: #8b949e; margin-top: 8px; }}
  .command {{
    background: #0d1117; border: 1px solid #21262d; border-radius: 4px;
    padding: 6px 10px; margin: 6px 0; font-size: 13px;
  }}
  .command code {{ color: #79c0ff; }}
  .file-write {{ margin: 8px 0; }}
  .file-label {{
    font-size: 12px; font-weight: 600; color: #d29922; margin-bottom: 4px;
  }}
  .code {{
    background: #0d1117; border: 1px solid #21262d; border-radius: 6px;
    padding: 12px; font-size: 12px; line-height: 1.5; overflow-x: auto;
    color: #c9d1d9; font-family: 'SF Mono', Menlo, monospace;
  }}
  .output {{
    background: #0d1117; border: 1px solid #1c2128; border-radius: 4px;
    padding: 8px 10px; font-size: 11px; color: #8b949e; overflow-x: auto;
    font-family: 'SF Mono', Menlo, monospace; margin: 6px 0;
    max-height: 200px; overflow-y: auto;
  }}
  .prompt {{
    font-size: 11px; color: #8b949e; max-height: 300px; overflow-y: auto;
    background: #0d1117; padding: 10px; border-radius: 4px;
  }}
  details summary {{
    cursor: pointer; color: #58a6ff; font-size: 12px;
  }}
  a {{ color: #58a6ff; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p class="subtitle">
  Trial: {trial_data['trial_dir']}<br>
  <a href="results.html">Back to results dashboard</a>
</p>

<div class="summary">
  <div class="stat">
    <div class="stat-value">{f'{reward:.2f}x' if reward else '--'}</div>
    <div class="stat-label">Speedup</div>
  </div>
  <div class="stat">
    <div class="stat-value">{n_steps}</div>
    <div class="stat-label">Steps</div>
  </div>
  <div class="stat">
    <div class="stat-value">{f'${cost:.2f}' if cost else '--'}</div>
    <div class="stat-label">Cost</div>
  </div>
</div>

{steps_html}
</body>
</html>"""


def main():
    if len(sys.argv) < 2:
        print("Usage: report.py <trial_dir> [title]")
        sys.exit(1)

    trial_dir = Path(sys.argv[1])
    title = sys.argv[2] if len(sys.argv) > 2 else f"Trial Report: {trial_dir.name}"

    data = extract_trial(trial_dir)
    html = generate_report(data, title)

    out_path = Path(__file__).resolve().parent / f"report-{trial_dir.name}.html"
    out_path.write_text(html)
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
