"""Simulated per-node hardware telemetry: the read side (agent) and the write side (injector).

Nothing here talks to real hardware. Each node has a directory holding
  gpu.json  - counters and readings a GPU/NIC exporter would report
  kern.log  - kernel log lines, where the NVIDIA driver reports Xid errors
"""
import json
import os
import re
import sys
from pathlib import Path

HEALTHY = {
    "gpu_temp_c": [55, 55, 55, 55],
    "ecc_dbe": 0,  # uncorrectable (double-bit) ECC errors since boot
    "ecc_sbe": 0,  # corrected (single-bit) ECC errors since boot
    "link_state": "ACTIVE",  # InfiniBand port state
    "link_downed": 0,  # InfiniBand LinkDownedCounter since boot
}
XID_RE = re.compile(r"NVRM: Xid \(PCI:[0-9a-f:.]+\): (\d+),")
XID_TEXT = {
    31: "pid=4242, name=python, Ch 00000008, intr 00000000. MMU Fault",
    48: "pid='<unknown>', name=<unknown>, An uncorrectable double bit error (DBE) has been detected",
    79: "pid='<unknown>', name=<unknown>, GPU has fallen off the bus.",
}
FAULTS = ("xid79", "xid48", "xid31", "ecc_dbe", "ecc_sbe", "overtemp", "link_flap", "link_down")


def read(base, node):
    """Return the node's telemetry with the Xid codes found in its kernel log, or None if unreadable."""
    try:
        t = json.loads((Path(base) / node / "gpu.json").read_text())
        log = (Path(base) / node / "kern.log").read_text()
    except (OSError, ValueError):
        return None
    if not isinstance(t, dict) or not HEALTHY.keys() <= t.keys():
        return None
    t["xids"] = [int(code) for code in XID_RE.findall(log)]
    return t


def _write(base, node, t):
    path = Path(base) / node / "gpu.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(t))
    os.replace(tmp, path)  # atomic, so the agent never reads a half-written file


def clear(base, node):
    """Model a repair plus reboot: counters back to zero, kernel log empty, readings nominal."""
    (Path(base) / node).mkdir(parents=True, exist_ok=True)
    (Path(base) / node / "kern.log").write_text("")
    _write(base, node, HEALTHY)


def inject(base, node, fault):
    t = json.loads((Path(base) / node / "gpu.json").read_text())
    if fault.startswith("xid"):
        code = int(fault[3:])
        with open(Path(base) / node / "kern.log", "a") as log:
            log.write(f"[ 8123.456789] NVRM: Xid (PCI:0000:3b:00): {code}, {XID_TEXT[code]}\n")
        return
    if fault == "ecc_dbe":
        t["ecc_dbe"] += 1
    elif fault == "ecc_sbe":
        t["ecc_sbe"] += 5
    elif fault == "overtemp":
        t["gpu_temp_c"][0] = 97
    elif fault == "link_flap":  # the link dropped and came back: counter moves, state stays ACTIVE
        t["link_downed"] += 1
    elif fault == "link_down":
        t["link_downed"] += 1
        t["link_state"] = "DOWN"
    else:
        raise ValueError(f"unknown fault {fault!r}; choose from {FAULTS} or 'clear'")
    _write(base, node, t)


if __name__ == "__main__":  # python3 -m fleet_health.telemetry c2 xid79 | c2 clear
    node, fault = sys.argv[1:3]
    base = os.environ.get("FH_TELEMETRY", "/fh/telemetry")
    clear(base, node) if fault == "clear" else inject(base, node, fault)
