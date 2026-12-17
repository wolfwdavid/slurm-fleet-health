"""Turn one telemetry snapshot into a severity and a human-readable reason. Pure functions."""
from enum import IntEnum


class Severity(IntEnum):
    OK = 0
    WARN = 1  # worth a graph and maybe a ticket; never a reason to drain
    DEGRADED = 2  # drain if it persists (see policy.DRAIN_AFTER); running jobs may finish
    FATAL = 3  # the GPU cannot be trusted: drain now and requeue what is running


# Xid codes that mean failed hardware. Everything else is treated as a warning.
FATAL_XIDS = {48: "double-bit ECC error", 79: "GPU fallen off the bus"}
# Xid codes normally caused by the user's own process (bad memory access, crashed app).
APP_XIDS = {13, 31, 43}

# Assumed thresholds; on real hardware take them from the GPU's reported slowdown temperature.
TEMP_WARN_C = 85
TEMP_DEGRADED_C = 92
FLAPS_DEGRADED = 3  # link flaps inside the policy window


def classify(t, recent_flaps):
    """Return (Severity, reason) for telemetry dict `t`; the worst finding wins."""
    findings = [(Severity.OK, "healthy")]
    for code in t["xids"]:
        if code in FATAL_XIDS:
            findings.append((Severity.FATAL, f"Xid {code} ({FATAL_XIDS[code]})"))
        else:
            kind = "application fault" if code in APP_XIDS else "unclassified"
            findings.append((Severity.WARN, f"Xid {code} ({kind})"))
    if t["ecc_dbe"] > 0:
        findings.append((Severity.FATAL, f"{t['ecc_dbe']} uncorrectable ECC error(s)"))
    if t["ecc_sbe"] > 0:
        findings.append((Severity.WARN, f"{t['ecc_sbe']} corrected ECC error(s)"))
    temp = max(t["gpu_temp_c"])
    if temp >= TEMP_DEGRADED_C:
        findings.append((Severity.DEGRADED, f"GPU temperature {temp}C"))
    elif temp >= TEMP_WARN_C:
        findings.append((Severity.WARN, f"GPU temperature {temp}C"))
    if t["link_state"] != "ACTIVE":
        findings.append((Severity.DEGRADED, f"InfiniBand link {t['link_state']}"))
    if recent_flaps >= FLAPS_DEGRADED:
        findings.append((Severity.DEGRADED, f"InfiniBand link flapping ({recent_flaps} recent flaps)"))
    elif recent_flaps > 0:
        findings.append((Severity.WARN, f"{recent_flaps} recent InfiniBand link flap(s)"))
    return max(findings, key=lambda f: f[0])
