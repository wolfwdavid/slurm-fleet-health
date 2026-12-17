# Fleet-health automation for a Slurm GPU cluster (simulated hardware, real Slurm)

<!-- BEGIN:headline -->
**Measured on a 4-node Slurm 23.11.4 cluster in Docker (simulated GPUs, simulated faults, real Slurm commands): 12 of 12 injected hardware faults drained the node, 0 false drains across 12 transient or benign events, and 13 of 13 requeued jobs ran to completion. Fault-to-drain time: median 0.96 s (max 2.1 s) for fatal faults, median 4.96 s (max 5.83 s) for faults that must persist first.**
<!-- END:headline -->

A health agent watches per-node hardware telemetry, decides which faults justify taking a node
out of service, and does it through ordinary Slurm commands: drain with a reason, requeue the
jobs that were running, resume when the node is clean again. A scripted experiment injects
faults while jobs run and measures what the agent did. The GPUs and the faults are simulated;
the scheduler, the drains and the requeues are not. See [What is simulated / limits](#what-is-simulated--limits).

## What it demonstrates

**Site Reliability Engineer, Fleet Health & Delivery**

- Node lifecycle automation against Slurm: `scontrol update ... State=DRAIN Reason=...`,
  `scontrol requeue`, `State=RESUME`, driven by `sinfo` and `squeue`.
- Fault triage that separates failed hardware (Xid 79, Xid 48, uncorrectable ECC) from
  application faults (Xid 31) and from noise (one hot reading, one link flap, corrected ECC).
- Hysteresis in both directions, so a single bad reading does not drain a node and a single
  good reading does not return it.
- Guard rails for automation: a cap on how much of the fleet the agent may remove, ownership
  recorded in the Slurm reason so operator drains are never undone, and "no telemetry" treated
  as unknown rather than healthy or faulty.
- Observability of the automation itself: Prometheus exporter, alert rules, Grafana dashboard.
- A measured result instead of a claim: the experiment and its raw output are in the repository.

**Compute Solution Architect**

- [docs/capacity-sizing.md](docs/capacity-sizing.md): a customer-style sizing note for a
  multi-node training run, with node count, spares, checkpoint interval, InfiniBand fabric
  size, Slurm scheduling policy and what to monitor. Every figure is computed by
  `sizing/calc.py` from stated assumptions.
- Slurm GRES configuration, requeue-safe checkpointing jobs, and the reasoning that links
  node fault rates to checkpoint policy and spare capacity.

The background this builds on is running PyTorch training as a user of a Slurm GPU cluster.
The project adds the operator's side of the same system. It is not a substitute for having
run a production fleet, and it does not claim to be.

## Architecture

```
fault injector ──writes──> telemetry files, one directory per node   (simulated)
                                   │ read every poll
                             health agent ── classify ── hysteresis + drain budget
                              │         │
        sinfo / squeue / scontrol       └── /metrics ──> Prometheus ──> alert rules, Grafana
                              │
                          slurmctld ──── slurmd on each node, GPUs advertised through GRES
```

- `fleet_health/classify.py`: telemetry snapshot to severity (OK, WARN, DEGRADED, FATAL) and reason.
- `fleet_health/policy.py`: streak counting and the decision (drain, drain and requeue, resume, blocked).
- `fleet_health/slurm.py`: the Slurm commands. `fleet_health/agent.py`: the loop and the exporter.
- `fleet_health/telemetry.py`: reads the simulated telemetry and is also the fault injector.
- `experiment/run_experiment.py`: the measurement. `jobs/train_sim.sh`: the checkpointing job.

FATAL faults drain immediately and requeue running jobs, because the work on that GPU is
already lost. DEGRADED faults drain only after they persist, and running jobs are left to
finish. WARN never drains.

## Results

<!-- BEGIN:results -->
| Injected event | Should drain | Runs | Drained | Fault to drain, s: median (min-max) | Jobs requeued | Clear to resume, s: median (min-max) |
|---|---|---|---|---|---|---|
| Xid 79, GPU off the bus | yes | 3 | 3 | 0.6 (0.4-2.1) | 6 of 6 running | 5.7 (5.6-5.8) |
| Over-temperature, one reading | no | 3 | 0 | - | 0 of 6 running | - |
| Double-bit ECC error | yes | 3 | 3 | 1.3 (0.6-2.0) | 5 of 5 running | 6.1 (5.8-6.2) |
| Single link flap | no | 3 | 0 | - | 0 of 6 running | - |
| Over-temperature, sustained | yes | 3 | 3 | 5.3 (4.4-5.8) | 0 of 6 running | 5.7 (5.6-5.9) |
| Xid 31, application fault | no | 3 | 0 | - | 0 of 5 running | - |
| Corrected ECC errors | no | 3 | 0 | - | 0 of 6 running | - |
| Link flapping | yes | 3 | 3 | 4.7 (4.4-5.3) | 0 of 5 running | 15.9 (15.4-15.9) |

| Check | Result |
|---|---|
| Scenarios passed | 24 of 24 |
| Missed drains | 0 |
| False drains | 0 |
| Drain actions logged by the agent / expected | 14 / 14 |
| Jobs submitted / completed all 40 steps | 57 / 57 |
| Jobs requeued by the agent / of those completed | 13 / 13 |
| Requeued jobs that restarted from a saved checkpoint | 9 |
| Drain budget: nodes faulted at once / drained / held back | 3 / 2 / 1 |
| Experiment duration | 379 s |
| Unit tests (no Docker needed) | 36 passed |

Settings for this run: agent poll every 2 s; drain after 3 consecutive
degraded polls (fatal faults drain on the first); resume after 3 consecutive clean polls;
link flaps summed over 10 polls; at most 50% of nodes out of
service by automation; 3 rounds; node state sampled every 0.2 s, which is the
resolution of the timings. Source: `results/experiment.json` (generated 2026-12-16T21:15:19Z).
<!-- END:results -->

"Fault to drain" is measured from the moment the fault is written to the telemetry file to
the moment `sinfo` reports the node as draining, sampled from outside the agent. A requeued
job counts as restarted from a checkpoint only if it had already saved one when it was
requeued; a job requeued in its first few steps correctly starts from zero.

### Monitoring stack

<!-- BEGIN:observability -->
| Check | Result |
|---|---|
| Prometheus scrape targets up | 1 |
| Alert rules loaded | 5 |
| Alerts that fired during the run | FleetDrainRateHigh, NodeDrainedByAgent |
| Agent actions as seen by Prometheus | blocked 1, drain 14, requeue 14, resume 14 |
| Grafana database / dashboard panels provisioned | ok / 7 |
| Series returned when querying through Grafana's datasource | 4 |

Source: `results/observability.json` (generated 2026-12-16T21:15:23Z).
<!-- END:observability -->

## Reproduce

Needs Docker and [uv](https://docs.astral.sh/uv/). Host ports used: 18101 (exporter),
18190 (Prometheus), 18130 (Grafana), all bound to localhost.

```bash
uv run pytest -q                                              # logic tests, no Docker
docker compose up -d --build                                  # controller, nodes, agent, Prometheus, Grafana
docker exec mistral-fh-ctl python3 -m experiment.run_experiment    # writes results/experiment.json
uv run python -m experiment.check_observability               # writes results/observability.json
uv run python -m sizing.calc                                  # writes results/sizing.json and docs/capacity-sizing.md
uv run python scripts/render_readme.py                        # refreshes the tables above
docker compose down -v
```

To poke at it by hand while the stack is up:

```bash
docker exec mistral-fh-ctl python3 -m fleet_health.telemetry c2 xid79
docker exec mistral-fh-ctl sinfo -N -o "%N %T %E"
docker exec mistral-fh-ctl python3 -m fleet_health.telemetry c2 clear
```

Node telemetry does not exist until the experiment or a `clear` creates it; until then the
agent reports the nodes as having no telemetry and takes no action.

## What is simulated / limits

- **There are no GPUs.** Each "GPU" is a copy of the null device listed in `gres.conf`. Slurm
  schedules and accounts for them as GRES and sets `CUDA_VISIBLE_DEVICES`, and that is all.
  No CUDA, no driver, no `nvidia-smi`, no DCGM.
- **There are no hardware faults.** The injector writes a JSON file and appends lines to a
  text file in the format the NVIDIA driver uses for Xid messages. The agent has never seen a
  real Xid, a real ECC counter, a real thermal sensor or a real InfiniBand port.
- **There is no InfiniBand and no multi-node job.** Link state is a field in a file. The jobs
  are shell loops that sleep and write a step counter; they do not run PyTorch.
- **The timings measure the control loop, not hardware.** Fault-to-drain time here is
  dominated by the poll interval and the persistence threshold. Real detection latency also
  depends on how quickly the driver, the exporter and the fabric report a fault.
- **Small and short.** A handful of containers on one laptop, a few repetitions of each
  scenario, one run. It says nothing about behaviour at fleet scale, about rare interleavings,
  or about polling `sinfo` for thousands of nodes.
- **The Slurm setup is a lab setup.** Everything runs as root, one munge key is baked into the
  image, node containers are privileged, there is no accounting database (so no `sacct`), no
  cgroup confinement, and the credential lifetime is shortened so requeued jobs restart quickly.
  The stock Slurm build in the image only starts jobs from the backfill pass when accounting
  is off, so backfill is set to run every second.
- **Automatic resume is too trusting for real hardware.** Here a node returns to service when
  its telemetry reads clean. After a real fatal Xid or uncorrectable ECC error a node should
  pass diagnostics, and often a human or a repair ticket, before it takes work again.
- **Thresholds are assumptions**, not vendor limits, and corrected-ECC handling is a simple
  non-zero check rather than a rate.
- **One agent, state in memory.** Streak counters are lost on restart (drain ownership is not,
  because it lives in the Slurm reason). No high availability, no leader election.
- **Alerting stops at Prometheus.** The rules load, but only the ones listed in the table
  above fired during the run; the others were never exercised. There is no Alertmanager and
  no routing. The Grafana dashboard is provisioned and its queries return data, but its layout
  has not been reviewed by eye.
- **The sizing note is a hypothetical.** Every input is an assumption and is labelled as one.
- Tested only with Docker Desktop on Windows (cgroup v2).
