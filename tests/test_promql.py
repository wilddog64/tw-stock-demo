import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


# Captured with promtool 3.1.0 on m4, 2026-11-30; scenario shapes reproduce the review run.
def test_dashboard_live_tile_queries_with_promtool(tmp_path):
    promtool = shutil.which("promtool")
    if not promtool:
        if os.environ.get("REQUIRE_PROMTOOL") == "1":
            pytest.fail("REQUIRE_PROMTOOL=1 but promtool not installed")
        pytest.skip("promtool not installed")

    root = Path(__file__).resolve().parents[1]
    dashboard = json.loads((root / "dashboards/tw-stock-demo.json").read_text(encoding="utf-8"))
    panels = dashboard["panels"]
    expressions = {
        panel["title"]: panel["targets"][0]["expr"].replace("$code", "0050")
        for panel in panels
        if panel.get("title") in ("Last price", "Change percent")
    }
    assert set(expressions) == {"Last price", "Change percent"}

    metrics = {
        "tw_stock_last_price": expressions["Last price"],
        "tw_stock_change_percent": expressions["Change percent"],
    }
    scenarios = [
        ("rollout", 60, "100x10 stale", "_x12 95x60", "2x10 stale", "_x12 -3x60", "95", "-3"),
        ("restart_while_closed", 120, "100x10 stale", "_x12 95x10 stale", "2x10 stale", "_x12 -3x10 stale", "95", "-3"),
        ("single_live_pod", 30, None, "98.85x31", None, "1.25x31", "98.85", "1.25"),
    ]

    def series(metric, pod, value_string):
        return {"series": f'{metric}{{code="0050",pod="{pod}"}}', "values": value_string}

    groups = []
    for name, eval_minute, old_price, new_price, old_change, new_change, expected_price, expected_change in scenarios:
        inputs = []
        if old_price is not None:
            inputs.extend([
                series("tw_stock_last_price", "old" if name == "rollout" else "a", old_price),
                series("tw_stock_change_percent", "old" if name == "rollout" else "a", old_change),
            ])
        inputs.extend([
            series("tw_stock_last_price", "new" if name == "rollout" else "b" if name == "restart_while_closed" else "only", new_price),
            series("tw_stock_change_percent", "new" if name == "rollout" else "b" if name == "restart_while_closed" else "only", new_change),
        ])
        for metric, expected in (("tw_stock_last_price", expected_price), ("tw_stock_change_percent", expected_change)):
            groups.append({
                    "name": f"{name}_{metric}",
                "interval": "1m",
                "input_series": inputs,
                "promql_expr_test": [{
                    "expr": metrics[metric],
                    "eval_time": f"{eval_minute}m",
                    "exp_samples": [{"labels": '{code="0050"}', "value": float(expected)}],
                }],
            })

    # This assertion expects the newest pod's value; plain max must fail it.
    mutant = 'max by (code) (last_over_time(tw_stock_last_price{code="0050"}[3d]))'
    mutant_group = {
        "name": "plain_max_mutant",
        "interval": "1m",
        "input_series": [
            series("tw_stock_last_price", "old", "100x10 stale"),
            series("tw_stock_last_price", "new", "_x12 95x60"),
        ],
        "promql_expr_test": [{
            "expr": mutant,
            "eval_time": "60m",
            "exp_samples": [{"labels": '{code="0050"}', "value": 95.0}],
        }],
    }
    expected_names = {
        f"{scenario}_{metric}"
        for scenario in ("rollout", "restart_while_closed", "single_live_pod")
        for metric in ("tw_stock_last_price", "tw_stock_change_percent")
    }
    assert {group["name"] for group in groups} == expected_names
    actual_file = tmp_path / "dashboard-promql.test.yml"
    mutant_file = tmp_path / "plain-max-mutant.test.yml"
    actual_file.write_text(json.dumps({"evaluation_interval": "1m", "tests": groups}, indent=2), encoding="utf-8")
    mutant_file.write_text(json.dumps({"evaluation_interval": "1m", "tests": [mutant_group]}, indent=2), encoding="utf-8")

    actual_data = json.loads(actual_file.read_text(encoding="utf-8"))
    mutant_data = json.loads(mutant_file.read_text(encoding="utf-8"))
    assert {group["name"] for group in actual_data["tests"]} == expected_names
    assert len(mutant_data["tests"]) == 1
    assert mutant_data["tests"][0]["name"] == "plain_max_mutant"

    actual = subprocess.run(
        [promtool, "test", "rules", str(actual_file)], cwd=root, capture_output=True, text=True,
    )
    assert actual.returncode == 0, f"promtool actual-query scenarios failed:\n{actual.stdout}\n{actual.stderr}"

    negative = subprocess.run(
        [promtool, "test", "rules", str(mutant_file)], cwd=root, capture_output=True, text=True,
    )
    output = negative.stdout + negative.stderr
    assert negative.returncode != 0, "plain max-by-code mutant unexpectedly passed\n" + output
    assert 'got: {code="0050"} 1E+02' in output, "mutant failed for an unexpected reason\n" + output
