"""Hysteresis and the drain/resume decision. No I/O, so it is fully unit-tested."""
from collections import deque
from dataclasses import dataclass, field
from itertools import pairwise

from .classify import Severity

POLL_INTERVAL_S = 2
DRAIN_AFTER = 3  # consecutive DEGRADED polls before a drain; FATAL drains on the first
RESUME_AFTER = 3  # consecutive OK polls before a resume; WARN does not count as OK
FLAP_WINDOW = 10  # polls over which link flaps are summed
MAX_UNAVAILABLE_FRACTION = 0.5  # never take the fleet below this by automation


@dataclass
class NodeState:
    bad_streak: int = 0
    ok_streak: int = 0
    link_downed: deque = field(default_factory=lambda: deque(maxlen=FLAP_WINDOW + 1))

    def recent_flaps(self, counter):
        """Record the link-down counter and return how much it rose inside the window."""
        self.link_downed.append(counter)
        # A counter that goes backwards was reset by a reboot; count that step as zero.
        return sum(max(b - a, 0) for a, b in pairwise(self.link_downed))


def decide(state, severity, owner, budget_left):
    """Update the node's streaks and return the action to take, or None.

    owner: "none"  - node is schedulable
           "agent" - node is drained and the reason carries this agent's prefix
           "other" - node is drained or down for any other reason; never touched
    Actions: "drain", "drain_requeue", "requeue", "resume", "blocked" (wanted to drain, no budget).
    """
    if severity >= Severity.DEGRADED:
        state.bad_streak += 1
        state.ok_streak = 0
    elif severity == Severity.OK:
        state.ok_streak += 1
        state.bad_streak = 0
    else:
        state.bad_streak = state.ok_streak = 0

    if owner == "other":
        return None
    if owner == "agent":
        if severity == Severity.FATAL:
            return "requeue"  # e.g. drained gracefully for heat, then the GPU died
        if state.ok_streak >= RESUME_AFTER:
            return "resume"
        return None
    if severity == Severity.FATAL:
        return "drain_requeue" if budget_left else "blocked"
    if severity == Severity.DEGRADED and state.bad_streak >= DRAIN_AFTER:
        return "drain" if budget_left else "blocked"
    return None
