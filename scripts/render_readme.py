"""Fill the generated blocks of README.md from the files in results/.

    uv run python scripts/render_readme.py
"""
import json
import re
import statistics
from pathlib import Path


def load(name):
    return json.loads(Path("results", name).read_text())


def spread(values):
    return f"{statistics.median(values):.1f} ({min(values):.1f}-{max(values):.1f})" if values else "-"


def blocks():
    exp, obs = load("experiment.json"), load("observability.json")
    s, c, b = exp["summary"], exp["config"], exp["budget_test"]
    tests = re.search(r"(\d+) passed", Path("results/pytest.txt").read_text()).group(1)
    fast, slow = s["detect_to_drain_s_immediate"], s["detect_to_drain_s_after_hysteresis"]

    headline = (
        f"**Measured on a {c['nodes']}-node Slurm {exp['slurm_version'].split()[-1]} cluster in Docker "
        f"(simulated GPUs, simulated faults, real Slurm commands): {s['drains_observed']} of {s['drains_expected']} "
        f"injected hardware faults drained the node, {s['false_drains']} false drains across "
        f"{s['no_drain_expected']} transient or benign events, and {s['requeued_jobs_completed']} of "
        f"{s['jobs_requeued_by_agent']} requeued jobs ran to completion. Fault-to-drain time: median "
        f"{fast['median']} s (max {fast['max']} s) for fatal faults, median {slow['median']} s "
        f"(max {slow['max']} s) for faults that must persist first.**"
    )

    rows = ["| Injected event | Should drain | Runs | Drained | Fault to drain, s: median (min-max) | Jobs requeued | Clear to resume, s: median (min-max) |",
            "|---|---|---|---|---|---|---|"]
    for name in dict.fromkeys(r["scenario"] for r in exp["scenarios"]):
        runs = [r for r in exp["scenarios"] if r["scenario"] == name]
        hit = [r for r in runs if r["drained"]]
        rows.append(
            f"| {name} | {'yes' if runs[0]['expect_drain'] else 'no'} | {len(runs)} | {len(hit)} "
            f"| {spread([r['detect_to_drain_s'] for r in hit])} "
            f"| {sum(r['jobs_requeued'] for r in runs)} of {sum(r['jobs_running_on_node'] for r in runs)} running "
            f"| {spread([r['clear_to_resume_s'] for r in hit if r['clear_to_resume_s'] is not None])} |")
    results = "\n".join(rows) + f"""

| Check | Result |
|---|---|
| Scenarios passed | {s['scenarios_passed']} of {s['scenarios_run']} |
| Missed drains | {s['missed_drains']} |
| False drains | {s['false_drains']} |
| Drain actions logged by the agent / expected | {s['agent_drain_actions']} / {s['expected_drain_actions']} |
| Jobs submitted / completed all {c['job_steps']} steps | {s['jobs_submitted']} / {s['jobs_completed_all_steps']} |
| Jobs requeued by the agent / of those completed | {s['jobs_requeued_by_agent']} / {s['requeued_jobs_completed']} |
| Requeued jobs that restarted from a saved checkpoint | {s['requeued_jobs_resumed_from_checkpoint']} |
| Drain budget: nodes faulted at once / drained / held back | {b['nodes_faulted']} / {b['nodes_drained']} / {b['nodes_blocked']} |
| Experiment duration | {s['duration_s']} s |
| Unit tests (no Docker needed) | {tests} passed |

Settings for this run: agent poll every {c['poll_interval_s']} s; drain after {c['drain_after_polls']} consecutive
degraded polls (fatal faults drain on the first); resume after {c['resume_after_polls']} consecutive clean polls;
link flaps summed over {c['flap_window_polls']} polls; at most {c['max_unavailable_fraction']:.0%} of nodes out of
service by automation; {c['rounds']} rounds; node state sampled every {c['sample_interval_s']} s, which is the
resolution of the timings. Source: `results/experiment.json` (generated {exp['generated_at']})."""

    observability = f"""| Check | Result |
|---|---|
| Prometheus scrape targets up | {obs['prometheus_targets_up']} |
| Alert rules loaded | {obs['prometheus_alert_rules_loaded']} |
| Alerts that fired during the run | {', '.join(obs['alerts_that_fired_in_last_hour']) or 'none'} |
| Agent actions as seen by Prometheus | {', '.join(f"{k} {v}" for k, v in sorted(obs['agent_actions_seen_by_prometheus'].items()))} |
| Grafana database / dashboard panels provisioned | {obs['grafana_database']} / {obs['grafana_dashboard_panels']} |
| Series returned when querying through Grafana's datasource | {obs['series_returned_through_grafana_datasource']} |

Source: `results/observability.json` (generated {obs['generated_at']})."""
    return {"headline": headline, "results": results, "observability": observability}


def main():
    readme = Path("README.md").read_text(encoding="utf-8")
    for name, text in blocks().items():
        pattern = rf"(<!-- BEGIN:{name} -->\n).*?(<!-- END:{name} -->)"
        readme, count = re.subn(pattern, lambda m: m.group(1) + text + "\n" + m.group(2), readme, flags=re.S)
        assert count == 1, f"README.md is missing the {name} block"
    Path("README.md").write_text(readme, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
