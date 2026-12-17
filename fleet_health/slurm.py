"""The few Slurm operations the agent needs, done with the normal command-line tools."""
import subprocess

REASON_PREFIX = "fh-agent:"  # marks drains this agent owns; it never resumes anything else


def owner(state, reason):
    """Who took the node out of service, judged from sinfo's state and reason."""
    if "drain" in state or "down" in state:
        return "agent" if reason.startswith(REASON_PREFIX) else "other"
    return "none"


class SlurmCli:
    def _run(self, *args):
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=10).stdout

    def nodes(self):
        """Return {node: (state, reason)}, e.g. {"c1": ("draining", "fh-agent: Xid 79 ...")}."""
        rows = (line.split("|", 2) for line in self._run("sinfo", "-h", "-N", "-o", "%N|%T|%E").splitlines())
        return {name: (state, reason) for name, state, reason in rows}

    def drain(self, node, reason):
        self._run("scontrol", "update", f"NodeName={node}", "State=DRAIN", f"Reason={reason}")

    def resume(self, node):
        # Slurm keeps the old reason on a resumed node; overwrite it so no stale ownership mark remains.
        self._run("scontrol", "update", f"NodeName={node}", "State=RESUME", "Reason=resumed by health agent")

    def running_jobs(self, node):
        return self._run("squeue", "-h", "-w", node, "-t", "RUNNING", "-o", "%A").split()

    def requeue(self, job_id):
        self._run("scontrol", "requeue", job_id)
