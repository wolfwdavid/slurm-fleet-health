import json
from pathlib import Path

from sizing.calc import fat_tree, plan, spare_nodes, training_nodes

A = json.loads(Path("sizing/assumptions.json").read_text())


def test_chosen_node_count_is_the_smallest_that_meets_the_deadline():
    nodes = training_nodes(A)
    assert plan(A, nodes)["wall_days"] <= A["deadline_days"] < plan(A, nodes - 1)["wall_days"]


def test_one_node_with_perfect_reliability_matches_hand_arithmetic():
    a = {**A, "node_mtbf_days": 1e12, "checkpoint_write_s": 1e-6, "restart_overhead_s": 0}
    expected_days = a["training_tokens"] / (a["gpus_per_node"] * a["tokens_per_gpu_second"]) / 86400
    assert plan(a, 1)["wall_days"] == round(expected_days, 1)


def test_slower_gpus_need_more_nodes():
    assert training_nodes({**A, "tokens_per_gpu_second": A["tokens_per_gpu_second"] / 2}) > training_nodes(A)


def test_spares_follow_the_poisson_quantile():
    a = {**A, "node_repair_days": 3, "node_mtbf_days": 60, "spare_confidence": 0.95}
    assert spare_nodes(a, 20) == 3  # mean 1.0 in repair: P(X<=2)=0.92, P(X<=3)=0.98
    assert spare_nodes({**a, "node_repair_days": 0}, 20) == 0


def test_fat_tree_counts():
    assert fat_tree(100, 40) == {"endpoints": 100, "leaf_switches": 5, "spine_switches": 3,
                                 "leaf_spine_cables": 100, "max_endpoints": 800}
