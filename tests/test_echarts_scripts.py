import json
import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BANNED = ("fetch", "XMLHttpRequest", "WebSocket", "document.", "window.", "locationService", "eventBus", "eval", "Function(", "import(")


def run_script(name, frame):
    node = shutil.which("node")
    if not node:
        if os.environ.get("REQUIRE_NODE") == "1":
            pytest.fail("REQUIRE_NODE=1 but node is not installed")
        pytest.skip("node is not installed")
    source = (ROOT / "dashboards/echarts" / name).read_text()
    harness = "const context={panel:{data:{series:" + json.dumps(frame) + "}}};\nconst result=(()=>{\n" + source + "\n})();\nconst labels=result.xAxis && result.xAxis.axisLabel && result.xAxis.axisLabel.formatter;\nconst axisFormat=result.yAxis && result.yAxis.axisLabel && result.yAxis.axisLabel.formatter;\nconst tooltipFormat=result.tooltip && result.tooltip.valueFormatter;\nconst values=context.panel.data.series[0] && context.panel.data.series[0].fields[0].values;\nconsole.log(JSON.stringify({result,label:labels&&values&&labels(values[values.length-1],values.length-1),axisFormat:axisFormat&&axisFormat(1234.5),tooltipFormat:tooltipFormat&&tooltipFormat(1234.5)}));"
    return json.loads(subprocess.check_output([node, "-e", harness], text=True))


def test_echarts_options_and_safety():
    dates = ["2026-10-08", "2026-10-12", "2026-12-31", "2027-01-04"]
    fields = [{"name": "trade_date", "values": dates}, {"name": "open", "values": [10, 11, 12, 13]}, {"name": "close", "values": [11, 10, 13, 12]}, {"name": "low", "values": [9, 8, 11, 10]}, {"name": "high", "values": [12, 12, 14, 14]}]
    fields += [{"name": name, "values": [None, None, None, None]} for name in ("ma5", "ma10", "ma20", "ma60")]
    kline = run_script("kline.js", [{"fields": fields}])
    assert kline["result"]["xAxis"]["type"] == "category" and kline["result"]["xAxis"]["data"] == dates
    assert kline["result"]["series"][0]["data"][0] == [10, 11, 9, 12]
    assert all(not series["showSymbol"] for series in kline["result"]["series"][1:])
    points = kline["result"]["series"][0]["markPoint"]["data"]
    assert len(points) == 2 and points[0]["coord"] == ["2026-10-12", 8] and points[1]["coord"] == ["2026-12-31", 14]
    assert points[0]["value"] == "最低 8.00(10/12)" and points[1]["value"] == "最高 14.00(12/31)"
    assert kline["label"] == "2027/01/04"
    assert kline["axisFormat"] == "1,234.50"
    assert kline["tooltipFormat"] == "1,234.50"
    bars = run_script("bars.js", [{"fields": [{"name":"trade_date","values":dates},{"name":"up_volume","values":[1000,None,3000,None]},{"name":"down_volume","values":[None,2000,None,4000]}]}])
    assert bars["result"]["xAxis"]["type"] == "category" and bars["result"]["xAxis"]["data"] == dates
    assert bars["result"]["series"][0]["itemStyle"]["color"] == "#f2495c" and bars["result"]["series"][1]["itemStyle"]["color"] == "#73bf69"
    assert bars["tooltipFormat"] == "1,235"
    for name in ("kline.js", "bars.js"):
        source=(ROOT/"dashboards/echarts"/name).read_text()
        assert not any(bad in source for bad in BANNED)


def test_echarts_empty_frames():
    assert run_script("kline.js", [])["result"] == {}
    assert run_script("bars.js", [{"fields": [{"name":"trade_date","values":[]}]}])["result"] == {}
