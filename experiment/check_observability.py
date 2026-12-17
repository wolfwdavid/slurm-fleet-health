"""Ask the running Prometheus and Grafana what they saw; writes results/observability.json.

    uv run python -m experiment.check_observability      (on the host, stack still up)
"""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

EXPORTER = "http://127.0.0.1:18101"
PROMETHEUS = "http://127.0.0.1:18190"
GRAFANA = "http://127.0.0.1:18130"


def get(url):
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read().decode()


def query(base, expr):
    data = json.loads(get(f"{base}/api/v1/query?query={urllib.parse.quote(expr)}"))
    return data["data"]["result"]


def main():
    rules = json.loads(get(f"{PROMETHEUS}/api/v1/rules"))["data"]["groups"]
    targets = json.loads(get(f"{PROMETHEUS}/api/v1/targets"))["data"]["activeTargets"]
    fired = query(PROMETHEUS, 'count by (alertname) (count_over_time(ALERTS{alertstate="firing"}[1h]))')
    actions = query(PROMETHEUS, "max by (action) (max_over_time(fh_agent_actions_total[1h]))")
    dashboard = json.loads(get(f"{GRAFANA}/api/dashboards/uid/fleet-health"))["dashboard"]
    via_grafana = query(f"{GRAFANA}/api/datasources/proxy/uid/fh-prometheus", "fh_node_severity")
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "exporter_metric_lines": len(get(f"{EXPORTER}/metrics").splitlines()),
        "prometheus_targets_up": sum(t["health"] == "up" for t in targets),
        "prometheus_alert_rules_loaded": sum(len(g["rules"]) for g in rules),
        "alerts_that_fired_in_last_hour": sorted(r["metric"]["alertname"] for r in fired),
        "agent_actions_seen_by_prometheus": {r["metric"]["action"]: int(float(r["value"][1])) for r in actions},
        "grafana_database": json.loads(get(f"{GRAFANA}/api/health"))["database"],
        "grafana_dashboard_panels": len(dashboard["panels"]),
        "series_returned_through_grafana_datasource": len(via_grafana),
    }
    Path("results/observability.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
