"""Fault-injection experiment. Run inside the controller container while the agent is up:

    docker exec mistral-fh-ctl python3 -m experiment.run_experiment

It keeps simulated training jobs running, injects faults one node at a time, watches Slurm
(not the agent) to see what happened, and writes results/experiment.json.
"""
import json
import re
import statistics
import subprocess
import time
import urllib.request
from pathlib import Path

from fleet_health import policy, telemetry
from fleet_health.slurm import REASON_PREFIX

TELEMETRY = "/fh/telemetry"
WORK = Path("/fh/work")
NODES = ["c1", "c2", "c3", "c4"]
ROUNDS = 3
JOB_STEPS = 40
BACKLOG = 10  # jobs kept queued or running; the cluster fits eight at a time
SAMPLE_S = 0.2  # how often node state is sampled from sinfo
TRANSIENT_HOLD_S = 1.5 * policy.POLL_INTERVAL_S  # seen by at most two polls
OBSERVE_S = (policy.DRAIN_AFTER + 2) * policy.POLL_INTERVAL_S  # watch window for "must not drain"
TIMEOUT_S = 90

# name, faults injected, transient?, expect drain, expect running jobs requeued
SCENARIOS = [
    ("Xid 79, GPU off the bus", ["xid79"], False, True, True),
    ("Over-temperature, one reading", ["overtemp"], True, False, False),
    ("Double-bit ECC error", ["ecc_dbe"], False, True, True),
    ("Single link flap", ["link_flap"], False, False, False),
    ("Over-temperature, sustained", ["overtemp"], False, True, False),
    ("Xid 31, application fault", ["xid31"], False, False, False),
    ("Corrected ECC errors", ["ecc_sbe"], False, False, False),
    ("Link flapping", ["link_flap"] * 4, False, True, False),
]


def sh(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def node_state(node):
    return sh("sinfo", "-h", "-N", "-n", node, "-o", "%T|%E").split("|", 1)


def drained(node):
    return "drain" in node_state(node)[0]


def running_on(node):
    return sh("squeue", "-h", "-w", node, "-t", "RUNNING", "-o", "%A").split()


def job_field(job, field):
    return re.search(rf"\b{field}=(\S+)", sh("scontrol", "show", "job", "-o", job)).group(1)


def wait_for(condition, timeout=TIMEOUT_S):
    """Seconds until condition() is true, or None on timeout."""
    start = time.time()
    while time.time() - start < timeout:
        if condition():
            return round(time.time() - start, 2)
        time.sleep(SAMPLE_S)
    return None


def top_up(jobs):
    for _ in range(BACKLOG - len(sh("squeue", "-h", "-o", "%A").split())):
        jobs.append(sh("sbatch", "--parsable", "-D", str(WORK), "-o", f"{WORK}/%j.out",
                       f"--export=ALL,STEPS={JOB_STEPS}", "jobs/train_sim.sh"))


def run_scenario(rnd, index, jobs):
    name, faults, transient, expect_drain, expect_requeue = SCENARIOS[index]
    node = NODES[(index + rnd) % len(NODES)]
    top_up(jobs)
    wait_for(lambda: running_on(node))
    on_node = running_on(node)
    restarts_before = {j: int(job_field(j, "Restarts")) for j in on_node}

    for fault in faults:
        telemetry.inject(TELEMETRY, node, fault)
    result = {"round": rnd + 1, "scenario": name, "node": node, "expect_drain": expect_drain,
              "expect_requeue": expect_requeue, "jobs_running_on_node": len(on_node)}
    if transient:
        time.sleep(TRANSIENT_HOLD_S)
        telemetry.clear(TELEMETRY, node)

    seconds = wait_for(lambda: drained(node), TIMEOUT_S if expect_drain else OBSERVE_S - transient * TRANSIENT_HOLD_S)
    result["drained"] = seconds is not None
    if result["drained"]:
        result["detect_to_drain_s"] = round(seconds + transient * TRANSIENT_HOLD_S, 2)
        result["drain_reason"] = node_state(node)[1]
        time.sleep(2 * policy.POLL_INTERVAL_S)  # give a wrongly issued requeue time to show up
    requeued = [j for j in on_node if int(job_field(j, "Restarts")) > restarts_before[j]]
    result["jobs_requeued"] = len(requeued)
    # A job that ended by itself in the instant before the drain has nothing left to requeue.
    handled = all(j in requeued or job_field(j, "JobState") == "COMPLETED" for j in on_node)

    telemetry.clear(TELEMETRY, node)
    if result["drained"]:
        result["clear_to_resume_s"] = wait_for(lambda: not drained(node))
    result["passed"] = (
        result["drained"] == expect_drain
        and (bool(on_node) and handled if expect_requeue else not requeued)
        and (not result["drained"] or result["clear_to_resume_s"] is not None)
    )
    print(json.dumps(result), flush=True)
    return result, requeued


def budget_test():
    """Three nodes fail at once; the agent may only take half the fleet out by itself."""
    since = time.time()
    victims = NODES[:3]
    for node in victims:
        telemetry.inject(TELEMETRY, node, "xid79")
    time.sleep(4 * policy.POLL_INTERVAL_S)
    drained_nodes = [n for n in NODES if drained(n)]
    blocked = [e["node"] for e in agent_log(since) if e["action"] == "blocked"]
    for node in victims:
        telemetry.clear(TELEMETRY, node)
    resumed = wait_for(lambda: not any(drained(n) for n in NODES))
    return {"nodes_faulted": len(victims), "nodes_drained": len(drained_nodes),
            "nodes_blocked": len(blocked), "all_resumed": resumed is not None,
            "passed": len(drained_nodes) == int(len(NODES) * policy.MAX_UNAVAILABLE_FRACTION)
            and len(blocked) == len(victims) - len(drained_nodes) and resumed is not None}


def agent_log(since):
    lines = Path("/fh/actions.jsonl").read_text().splitlines() if Path("/fh/actions.jsonl").exists() else []
    return [e for e in map(json.loads, lines) if e["ts"] >= since]


def stats(values):
    return {"n": len(values), "min": min(values), "median": round(statistics.median(values), 2), "max": max(values)}


def main():
    started = time.time()
    metrics = urllib.request.urlopen("http://agent:9101/metrics", timeout=5).read().decode()
    last_poll = float(re.search(r"fh_agent_last_poll_timestamp_seconds (\S+)", metrics).group(1))
    assert started - last_poll < 3 * policy.POLL_INTERVAL_S, "agent is not polling"
    WORK.mkdir(exist_ok=True)
    for node in NODES:
        telemetry.clear(TELEMETRY, node)
    assert wait_for(lambda: not any(drained(n) for n in NODES)) is not None, "cluster not healthy at start"

    jobs, requeued, scenarios = [], set(), []
    for rnd in range(ROUNDS):
        for index in range(len(SCENARIOS)):
            result, moved = run_scenario(rnd, index, jobs)
            scenarios.append(result)
            requeued.update(moved)
    budget = budget_test()
    print(json.dumps(budget), flush=True)
    drain_actions = sum(e["action"] == "drain" for e in agent_log(started))

    all_done = wait_for(lambda: not sh("squeue", "-h", "-o", "%A"), timeout=600) is not None
    finished = [j for j in jobs if job_field(j, "JobState") == "COMPLETED"
                and (WORK / f"{j}.out").read_text().rstrip().endswith(f"done step={JOB_STEPS}")]
    restarted = [j for j in jobs if int(job_field(j, "Restarts")) > 0]
    resumed_from_ckpt = [j for j in restarted
                         if re.search(r"restart=[1-9]\d* from_step=[1-9]", (WORK / f"{j}.out").read_text())]

    expect = [s for s in scenarios if s["expect_drain"]]
    quiet = [s for s in scenarios if not s["expect_drain"]]
    hit = [s for s in expect if s["drained"]]
    summary = {
        "scenarios_run": len(scenarios),
        "scenarios_passed": sum(s["passed"] for s in scenarios),
        "drains_expected": len(expect),
        "drains_observed": len(hit),
        "missed_drains": len(expect) - len(hit),
        "no_drain_expected": len(quiet),
        "false_drains": sum(s["drained"] for s in quiet),
        "agent_drain_actions": drain_actions,
        "expected_drain_actions": len(expect) + int(len(NODES) * policy.MAX_UNAVAILABLE_FRACTION),
        "detect_to_drain_s_immediate": stats([s["detect_to_drain_s"] for s in hit if s["expect_requeue"]]),
        "detect_to_drain_s_after_hysteresis": stats([s["detect_to_drain_s"] for s in hit if not s["expect_requeue"]]),
        "clear_to_resume_s": stats([s["clear_to_resume_s"] for s in hit if s["clear_to_resume_s"] is not None]),
        "jobs_submitted": len(jobs),
        "jobs_completed_all_steps": len(finished),
        "jobs_requeued_by_agent": len(restarted),
        "jobs_requeued_in_fault_scenarios": len(requeued),
        "requeued_jobs_completed": len(set(restarted) & set(finished)),
        "requeued_jobs_resumed_from_checkpoint": len(resumed_from_ckpt),
        "queue_drained_before_timeout": all_done,
        "duration_s": round(time.time() - started),
    }
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "slurm_version": sh("scontrol", "--version"),
        "config": {
            "nodes": len(NODES), "simulated_gpus_per_node": 4, "gpus_per_job": 2, "job_steps": JOB_STEPS,
            "rounds": ROUNDS, "poll_interval_s": policy.POLL_INTERVAL_S, "drain_after_polls": policy.DRAIN_AFTER,
            "resume_after_polls": policy.RESUME_AFTER, "flap_window_polls": policy.FLAP_WINDOW,
            "max_unavailable_fraction": policy.MAX_UNAVAILABLE_FRACTION,
            "transient_hold_s": TRANSIENT_HOLD_S, "observe_s": OBSERVE_S, "sample_interval_s": SAMPLE_S,
        },
        "summary": summary,
        "budget_test": budget,
        "scenarios": scenarios,
    }
    Path("results").mkdir(exist_ok=True)
    Path("results/experiment.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
