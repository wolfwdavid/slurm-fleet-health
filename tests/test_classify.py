import pytest

from fleet_health import telemetry
from fleet_health.classify import Severity, classify


@pytest.fixture
def node(tmp_path):
    telemetry.clear(tmp_path, "c1")
    return tmp_path


def severity_after(base, *faults, flaps=0):
    for fault in faults:
        telemetry.inject(base, "c1", fault)
    return classify(telemetry.read(base, "c1"), flaps)


def test_healthy_node_is_ok(node):
    assert severity_after(node) == (Severity.OK, "healthy")


@pytest.mark.parametrize("fault", ["xid79", "xid48", "ecc_dbe"])
def test_hardware_failures_are_fatal(node, fault):
    assert severity_after(node, fault)[0] == Severity.FATAL


@pytest.mark.parametrize("fault", ["xid31", "ecc_sbe"])
def test_application_faults_and_corrected_errors_only_warn(node, fault):
    assert severity_after(node, fault)[0] == Severity.WARN


@pytest.mark.parametrize("fault", ["overtemp", "link_down"])
def test_sustainable_faults_are_degraded(node, fault):
    assert severity_after(node, fault)[0] == Severity.DEGRADED


def test_link_flaps_warn_until_they_reach_the_flapping_threshold(node):
    assert severity_after(node, flaps=1)[0] == Severity.WARN
    assert severity_after(node, flaps=3)[0] == Severity.DEGRADED


def test_worst_finding_wins_and_names_the_cause(node):
    severity, reason = severity_after(node, "xid31", "overtemp", "xid79")
    assert severity == Severity.FATAL
    assert reason == "Xid 79 (GPU fallen off the bus)"


def test_clear_models_a_reboot(node):
    severity_after(node, "xid79", "ecc_dbe", "link_down")
    telemetry.clear(node, "c1")
    assert severity_after(node)[0] == Severity.OK


def test_missing_or_corrupt_telemetry_reads_as_none(node):
    assert telemetry.read(node, "c9") is None
    (node / "c1" / "gpu.json").write_text("{not json")
    assert telemetry.read(node, "c1") is None
    (node / "c1" / "gpu.json").write_text('{"ecc_dbe": 0}')
    assert telemetry.read(node, "c1") is None
