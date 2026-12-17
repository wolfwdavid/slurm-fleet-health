"""The agent loop against a fake Slurm and real telemetry files in a temp directory."""
import json

import pytest

from fleet_health import telemetry
from fleet_health.agent import Agent
from fleet_health.policy import DRAIN_AFTER, RESUME_AFTER
from fleet_health.slurm import REASON_PREFIX

NODES = ["c1", "c2", "c3", "c4"]


class FakeSlurm:
    def __init__(self):
        self.state = {n: ("idle", "none") for n in NODES}
        self.jobs = {n: [] for n in NODES}
        self.requeued = []

    def nodes(self):
        return dict(self.state)

    def drain(self, node, reason):
        self.state[node] = ("drained", reason)

    def resume(self, node):
        self.state[node] = ("idle", "none")

    def running_jobs(self, node):
        return list(self.jobs[node])

    def requeue(self, job_id):
        self.requeued.append(job_id)
        for jobs in self.jobs.values():
            if job_id in jobs:
                jobs.remove(job_id)


@pytest.fixture
def rig(tmp_path):
    for n in NODES:
        telemetry.clear(tmp_path, n)
    slurm = FakeSlurm()
    return slurm, Agent(slurm, tmp_path, tmp_path / "actions.jsonl"), tmp_path


def polls(agent, n):
    for _ in range(n):
        agent.poll()


def test_fatal_fault_drains_with_reason_and_requeues_running_jobs(rig):
    slurm, agent, base = rig
    slurm.jobs["c2"] = ["101", "102"]
    telemetry.inject(base, "c2", "xid79")
    agent.poll()
    assert slurm.state["c2"] == ("drained", f"{REASON_PREFIX} Xid 79 (GPU fallen off the bus)")
    assert slurm.requeued == ["101", "102"]
    assert slurm.state["c1"][0] == "idle"
    log = [json.loads(line) for line in (base / "actions.jsonl").read_text().splitlines()]
    assert [(e["node"], e["action"]) for e in log] == [("c2", "drain"), ("c2", "requeue"), ("c2", "requeue")]


def test_sustained_overtemp_drains_without_requeue_then_resumes_after_clear(rig):
    slurm, agent, base = rig
    slurm.jobs["c3"] = ["201"]
    telemetry.inject(base, "c3", "overtemp")
    polls(agent, DRAIN_AFTER - 1)
    assert slurm.state["c3"][0] == "idle"
    agent.poll()
    assert slurm.state["c3"][0] == "drained"
    assert slurm.requeued == []
    telemetry.clear(base, "c3")
    polls(agent, RESUME_AFTER - 1)
    assert slurm.state["c3"][0] == "drained"
    agent.poll()
    assert slurm.state["c3"] == ("idle", "none")


def test_transient_overtemp_does_not_drain(rig):
    slurm, agent, base = rig
    telemetry.inject(base, "c1", "overtemp")
    polls(agent, DRAIN_AFTER - 1)
    telemetry.clear(base, "c1")
    polls(agent, 10)
    assert slurm.state["c1"] == ("idle", "none")
    assert agent.actions["drain"] == 0


def test_single_link_flap_warns_but_repeated_flaps_drain(rig):
    slurm, agent, base = rig
    agent.poll()
    telemetry.inject(base, "c4", "link_flap")
    polls(agent, 20)
    assert slurm.state["c4"][0] == "idle"
    for _ in range(3):
        telemetry.inject(base, "c4", "link_flap")
    polls(agent, DRAIN_AFTER)
    assert slurm.state["c4"][0] == "drained"
    assert "flapping" in slurm.state["c4"][1]


def test_operator_drains_are_left_alone(rig):
    slurm, agent, base = rig
    slurm.state["c1"] = ("drained", "kernel upgrade")
    polls(agent, RESUME_AFTER + 2)
    assert slurm.state["c1"] == ("drained", "kernel upgrade")


def test_drain_budget_caps_simultaneous_drains(rig):
    slurm, agent, base = rig
    for n in ("c1", "c2", "c3"):
        telemetry.inject(base, n, "xid79")
    polls(agent, 3)
    drained = [n for n in NODES if slurm.state[n][0] == "drained"]
    assert drained == ["c1", "c2"]
    assert agent.blocked == {"c3"}
    assert agent.actions["blocked"] == 1  # recorded once, not once per poll
    assert 'fh_node_drain_blocked{node="c3"} 1' in agent.metrics
    telemetry.clear(base, "c1")
    polls(agent, RESUME_AFTER + 1)  # c1 resumes, which frees budget for c3
    assert slurm.state["c3"][0] == "drained"
    assert agent.blocked == set()


def test_missing_telemetry_causes_no_action_and_is_exported(rig):
    slurm, agent, base = rig
    (base / "c2" / "gpu.json").unlink()
    polls(agent, 5)
    assert slurm.state["c2"] == ("idle", "none")
    assert 'fh_node_telemetry_ok{node="c2"} 0' in agent.metrics
    assert 'fh_node_telemetry_ok{node="c1"} 1' in agent.metrics
