"""Health agent: poll telemetry, classify, apply the policy through Slurm, export metrics."""
import json
import os
import subprocess
import threading
import time
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import telemetry
from .classify import classify
from .policy import MAX_UNAVAILABLE_FRACTION, POLL_INTERVAL_S, NodeState, decide
from .slurm import REASON_PREFIX, SlurmCli, owner


class Agent:
    def __init__(self, slurm, telemetry_dir, log_path):
        self.slurm = slurm
        self.telemetry_dir = telemetry_dir
        self.log_path = log_path
        self.states = defaultdict(NodeState)
        self.blocked = set()  # nodes the agent wants to drain but may not
        self.actions = Counter()
        self.errors = 0
        self.metrics = ""

    def poll(self):
        nodes = self.slurm.nodes()
        owners = {name: owner(state, reason) for name, (state, reason) in nodes.items()}
        budget = int(len(nodes) * MAX_UNAVAILABLE_FRACTION) - sum(o != "none" for o in owners.values())
        gauges = []
        for name in sorted(nodes):
            t = telemetry.read(self.telemetry_dir, name)
            if t is None:  # no data is not evidence of a fault: alert on it, do not act on it
                gauges.append(f'fh_node_telemetry_ok{{node="{name}"}} 0')
                continue
            state = self.states[name]
            severity, why = classify(t, state.recent_flaps(t["link_downed"]))
            action = decide(state, severity, owners[name], budget > 0)

            if action in ("drain", "drain_requeue"):
                self.slurm.drain(name, f"{REASON_PREFIX} {why}")
                owners[name] = "agent"
                budget -= 1
                self._record(name, "drain", why)
            if action in ("drain_requeue", "requeue"):
                self._requeue_jobs(name, why)
            if action == "resume":
                self.slurm.resume(name)
                owners[name] = "none"
                self._record(name, "resume", why)
            if action != "blocked":
                self.blocked.discard(name)
            elif name not in self.blocked:  # record the transition, not every poll
                self.blocked.add(name)
                self._record(name, "blocked", why)

            gauges += [
                f'fh_node_telemetry_ok{{node="{name}"}} 1',
                f'fh_node_severity{{node="{name}"}} {int(severity)}',
                f'fh_node_gpu_temp_max_celsius{{node="{name}"}} {max(t["gpu_temp_c"])}',
                f'fh_node_drained_by_agent{{node="{name}"}} {int(owners[name] == "agent")}',
                f'fh_node_drain_blocked{{node="{name}"}} {int(name in self.blocked)}',
            ]
        gauges += [f'fh_agent_actions_total{{action="{a}"}} {self.actions[a]}'
                   for a in ("drain", "resume", "requeue", "blocked")]
        gauges += [f"fh_agent_errors_total {self.errors}", f"fh_agent_last_poll_timestamp_seconds {time.time():.3f}"]
        self.metrics = "\n".join(gauges) + "\n"

    def _requeue_jobs(self, node, why):
        for job_id in self.slurm.running_jobs(node):
            try:
                self.slurm.requeue(job_id)
            except subprocess.CalledProcessError:  # the job ended between squeue and requeue
                self.errors += 1
                continue
            self._record(node, "requeue", why, job=job_id)

    def _record(self, node, action, why, **extra):
        self.actions[action] += 1
        entry = {"ts": round(time.time(), 3), "node": node, "action": action, "reason": why, **extra}
        print(json.dumps(entry), flush=True)
        with open(self.log_path, "a") as log:
            log.write(json.dumps(entry) + "\n")


def serve_metrics(agent, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = agent.metrics.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    threading.Thread(target=ThreadingHTTPServer(("", port), Handler).serve_forever, daemon=True).start()


def main():
    agent = Agent(SlurmCli(), os.environ.get("FH_TELEMETRY", "/fh/telemetry"), "/fh/actions.jsonl")
    serve_metrics(agent, 9101)
    while True:
        started = time.monotonic()
        try:
            agent.poll()
        except (subprocess.SubprocessError, OSError) as exc:  # slurmctld down or restarting
            agent.errors += 1
            print(f"poll failed: {exc}", flush=True)
        time.sleep(max(0.0, POLL_INTERVAL_S - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
