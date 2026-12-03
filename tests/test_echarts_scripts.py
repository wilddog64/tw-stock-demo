import json
import re
import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BANNED = ("fetch", "XMLHttpRequest", "WebSocket", "document.", "window.", "locationService", "eventBus", "eval", "Function(", "import(")
BANNED_WORDS = re.compile(r"\b(window|document|globalThis|self|parent|frames|opener|constructor)\b")


def run_script(name, frame):
    node = shutil.which("node")
    if not node:
        if os.environ.get("REQUIRE_NODE") == "1":
            pytest.fail("REQUIRE_NODE=1 but node is not installed")
        pytest.skip("node is not installed")
    source = (ROOT / "dashboards/echarts" / name).read_text()
    harness = "const context={panel:{data:{series:" + json.dumps(frame) + "}}};\nconst result=(()=>{\n" + source + "\n})();\nconst labels=result.xAxis&&result.xAxis.axisLabel&&result.xAxis.axisLabel.formatter;\nconst axisFormat=result.yAxis&&result.yAxis.axisLabel&&result.yAxis.axisLabel.formatter;\nconst tooltipFormat=result.tooltip&&result.tooltip.valueFormatter;\nconst dates=context.panel.data.series[0]&&context.panel.data.series[0].fields.find(f=>f.name==='trade_date').values;\nconsole.log(JSON.stringify({result,labels:labels&&dates&&dates.map((v,i)=>labels(v,i)),axisFormat:axisFormat&&axisFormat(1234.5),axisNull:axisFormat&&axisFormat(null),tooltipFormat:tooltipFormat&&tooltipFormat(1234.5),tooltipNull:tooltipFormat&&tooltipFormat(null),tooltipBad:tooltipFormat&&tooltipFormat('not numeric')}));"
    return json.loads(subprocess.check_output([node, "-e", harness], text=True))


def frame(dates, **columns):
    return [{"fields": [{"name": "trade_date", "values": dates}] + [{"name": name, "values": values} for name, values in columns.items()]}]


def test_echarts_labels_and_null_formatters():
    dates = ["2026-01-05", "2026-01-06", "2026-02-07"]
    for script in ("kline.js", "bars.js"):
        same_year = run_script(script, frame(dates, close=[1, 2, 3]))
        assert same_year["labels"] == ["2026/01/05", "01/06", "02/07"]
        across_years = run_script(script, frame(["2026-12-31", "2027-01-04"], close=[1, 2]))
        assert across_years["labels"] == ["26/12/31", "27/01/04"]
        assert same_year["tooltipNull"] == same_year["axisNull"] == "-"
        assert same_year["tooltipBad"] == "-"
        assert same_year["axisFormat"] == ("1,234.50" if script == "kline.js" else "1,235")
        assert same_year["tooltipFormat"] == ("1,234.50" if script == "kline.js" else "1,235")


def test_echarts_kline_markers():
    result = run_script("kline.js", frame(["2026-01-05", "2026-01-06", "2026-01-07"], open=[1, 2, 3], close=[2, 3, 2], low=[None, 1, 2], high=[3, None, 4]))["result"]
    points = result["series"][0]["markPoint"]["data"]
    assert len(points) == 2
    low, high = points
    assert low["value"] == "最低 1.00(1/6)" and low["symbol"] == "arrow" and low["symbolRotate"] == 0 and low["symbolOffset"] == [0, 8] and low["label"]["position"] == "bottom"
    assert high["value"] == "最高 4.00(1/7)" and high["symbol"] == "arrow" and high["symbolRotate"] == 180 and high["symbolOffset"] == [0, -8] and high["label"]["position"] == "top"
    single = run_script("kline.js", frame(["2026-01-05"], open=[1], close=[1], low=[8], high=[8]))["result"]["series"][0]["markPoint"]["data"]
    assert all(point["value"].endswith("(1/5)") for point in single)


def test_echarts_empty_frames_and_safety():
    for name in ("kline.js", "bars.js"):
        assert run_script(name, [])["result"] == {}
        assert run_script(name, frame([], close=[]))["result"] == {}
        source = (ROOT / "dashboards/echarts" / name).read_text()
        assert not any(bad in source for bad in BANNED)
        assert not BANNED_WORDS.search(source), BANNED_WORDS.search(source)
