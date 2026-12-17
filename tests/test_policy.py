from fleet_health.classify import Severity
from fleet_health.policy import DRAIN_AFTER, FLAP_WINDOW, RESUME_AFTER, NodeState, decide

OK, WARN, DEGRADED, FATAL = Severity.OK, Severity.WARN, Severity.DEGRADED, Severity.FATAL


def run(severities, owner="none", budget_left=True):
    state = NodeState()
    return [decide(state, s, owner, budget_left) for s in severities]


def test_fatal_drains_and_requeues_on_the_first_reading():
    assert run([FATAL]) == ["drain_requeue"]


def test_degraded_drains_only_after_enough_consecutive_readings():
    assert run([DEGRADED] * DRAIN_AFTER) == [None] * (DRAIN_AFTER - 1) + ["drain"]


def test_transient_degraded_readings_never_drain():
    transient = [DEGRADED] * (DRAIN_AFTER - 1) + [OK]
    assert run(transient * 5) == [None] * len(transient) * 5


def test_a_warning_breaks_a_degraded_streak():
    assert run([DEGRADED, DEGRADED, WARN, DEGRADED, DEGRADED]) == [None] * 5


def test_warnings_alone_never_drain():
    assert run([WARN] * 50) == [None] * 50


def test_resume_needs_consecutive_clean_readings():
    assert run([OK] * RESUME_AFTER, owner="agent") == [None] * (RESUME_AFTER - 1) + ["resume"]


def test_a_warning_restarts_the_resume_count():
    readings = [OK] * (RESUME_AFTER - 1) + [WARN] + [OK] * RESUME_AFTER
    assert run(readings, owner="agent") == [None] * (len(readings) - 1) + ["resume"]


def test_a_node_drained_for_heat_gets_its_jobs_requeued_if_it_turns_fatal():
    assert run([DEGRADED, FATAL], owner="agent") == [None, "requeue"]


def test_nodes_drained_by_someone_else_are_never_touched():
    assert run([FATAL, FATAL, OK, OK, OK, OK], owner="other") == [None] * 6


def test_no_budget_means_blocked_instead_of_drain():
    assert run([FATAL], budget_left=False) == ["blocked"]
    assert run([DEGRADED] * DRAIN_AFTER, budget_left=False)[-1] == "blocked"


def test_recent_flaps_counts_increases_inside_the_window():
    state = NodeState()
    assert [state.recent_flaps(c) for c in (0, 1, 1, 3)] == [0, 1, 1, 3]


def test_recent_flaps_forgets_old_flaps_and_survives_a_counter_reset():
    state = NodeState()
    state.recent_flaps(0)
    state.recent_flaps(4)
    assert state.recent_flaps(0) == 4  # reboot reset the counter: not a negative flap count
    for _ in range(FLAP_WINDOW):
        last = state.recent_flaps(0)
    assert last == 0
