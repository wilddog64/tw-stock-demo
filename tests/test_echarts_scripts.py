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
    def markers(lows, highs):
        dates = [f"2026-01-{day:02d}" for day in range(5, 5 + len(lows))]
        result = run_script("kline.js", frame(dates, open=[1] * len(dates), close=[1] * len(dates), low=lows, high=highs))["result"]
        return result["series"][0]["markPoint"]["data"]

    def assert_marker(point, *, color, position, distance, align, rotate, offset, value):
        assert point["value"] == value
        assert point["symbol"] == "arrow"
        assert point["symbolRotate"] == rotate
        assert point["symbolOffset"] == offset
        assert point["symbolSize"] == 12
        assert point["itemStyle"] == {"color": color}
        label = {key: value for key, value in point["label"].items() if key != "formatter"}
        expected = {"show": True, "color": color, "position": position, "distance": distance}
        if align is not None:
            expected["align"] = align
        assert label == expected

    fixtures = [
        ([1], [1], "right", "left"),
        ([2, 1], [1, 2], "left", "center"),
        ([3, 1, 4, 2], [1, 3, 2, 4], "right", "center"),
        ([3, 4, 1, 2], [4, 1, 2, 3], "left", "left"),
        ([1, 2, 3, 4, 5, 6, 7], [7, 6, 5, 4, 3, 2, 1], "right", "left"),
        ([1, 2, 3, 4, 5, 6, 7], [1, 7, 2, 3, 4, 5, 6], "right", "left"),
        ([7, 6, 5, 4, 3, 2, 1], [1, 2, 3, 7, 4, 5, 6], "left", "center"),
        ([1, 2, 3, 4, 5, 6, 7], [1, 2, 3, 4, 5, 6, 7], "right", "right"),
    ]
    for lows, highs, low_side, high_align in fixtures:
        points = markers(lows, highs)
        low, high = points
        low_index = lows.index(min(lows))
        high_index = highs.index(max(highs))
        low_day = 5 + low_index
        high_day = 5 + high_index
        assert_marker(low, color="#73bf69", position=low_side, distance=6, align=None, rotate=0, offset=[0, 8], value=f"最低 {min(lows):,.2f}(1/{low_day})")
        assert_marker(high, color="#f2495c", position="top", distance=8, align=high_align, rotate=180, offset=[0, -8], value=f"最高 {max(highs):,.2f}(1/{high_day})")

    # Today's three-candle shape: low on the middle candle, high on the last.
    points = markers([None, 1, 2], [3, None, 4])
    low, high = points
    assert_marker(low, color="#73bf69", position="right", distance=6, align=None, rotate=0, offset=[0, 8], value="最低 1.00(1/6)")
    assert_marker(high, color="#f2495c", position="top", distance=8, align="center", rotate=180, offset=[0, -8], value="最高 4.00(1/7)")


def test_echarts_empty_frames_and_safety():
    for name in ("kline.js", "bars.js"):
        assert run_script(name, [])["result"] == {}
        assert run_script(name, frame([], close=[]))["result"] == {}
        source = (ROOT / "dashboards/echarts" / name).read_text()
        assert not any(bad in source for bad in BANNED)
        assert not BANNED_WORDS.search(source), BANNED_WORDS.search(source)
