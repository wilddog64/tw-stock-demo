import json, pathlib, subprocess, shutil
import pytest


TREND_SQL = "WITH b AS (SELECT code, trade_date, close FROM daily_bar WHERE code <> 'TAIEX' UNION ALL SELECT code, trade_date, close FROM index_bar WHERE code = 'TAIEX'), m AS (SELECT code, trade_date, close, avg(close) OVER (PARTITION BY code ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20, row_number() OVER (PARTITION BY code ORDER BY trade_date) AS n FROM b), s AS (SELECT code, trade_date, close, ma20, n, lag(ma20, 5) OVER (PARTITION BY code ORDER BY trade_date) AS ma20_prev, row_number() OVER (PARTITION BY code ORDER BY trade_date DESC) AS latest FROM m) SELECT CASE WHEN s.code = 'TAIEX' THEN 'TAIEX 加權指數' ELSE s.code || CASE WHEN t.name IS NOT NULL AND t.name <> s.code THEN ' ' || t.name ELSE '' END END AS code, to_char(s.trade_date, 'MM/DD') AS trade_date, s.close, CASE WHEN s.n >= 25 THEN round(s.ma20, 2) END AS ma20, CASE WHEN s.n < 25 THEN NULL WHEN s.close > s.ma20 THEN '均線上' WHEN s.close < s.ma20 THEN '均線下' ELSE '貼近均線' END AS position, CASE WHEN s.n < 25 THEN NULL WHEN s.ma20 > s.ma20_prev THEN '往上' WHEN s.ma20 < s.ma20_prev THEN '往下' ELSE '持平' END AS ma20_direction, CASE WHEN s.n < 25 THEN '資料不足' WHEN s.close > s.ma20 AND s.ma20 > s.ma20_prev THEN '偏多' WHEN s.close < s.ma20 AND s.ma20 < s.ma20_prev THEN '偏空' ELSE '整理' END AS signal FROM s LEFT JOIN ticker t ON t.code = s.code WHERE s.latest = 1 ORDER BY (s.code <> 'TAIEX'), s.code"
TREND_TILE_SQL = "WITH m AS (SELECT trade_date, close, avg(close) OVER (ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20, row_number() OVER (ORDER BY trade_date) AS n FROM daily_bar WHERE code = ${code:sqlstring}), s AS (SELECT close, ma20, n, lag(ma20, 5) OVER (ORDER BY trade_date) AS ma20_prev, row_number() OVER (ORDER BY trade_date DESC) AS latest FROM m) SELECT CASE WHEN n < 25 THEN '資料不足' WHEN close > ma20 AND ma20 > ma20_prev THEN '偏多' WHEN close < ma20 AND ma20 < ma20_prev THEN '偏空' ELSE '整理' END AS signal FROM s WHERE latest = 1"
SIGNAL_MAPPINGS = [{'type': 'value', 'options': {'偏多': {'color': 'red', 'index': 0}, '偏空': {'color': 'green', 'index': 1}, '整理': {'color': 'gray', 'index': 2}, '資料不足': {'color': 'transparent', 'index': 3}}}]
TREND_FIELD_CONFIG = {'defaults': {'custom': {'minWidth': 50, 'wrapText': True, 'wrapHeaderText': True}}, 'overrides': [{'matcher': {'id': 'byName', 'options': 'code'}, 'properties': [{'id': 'displayName', 'value': 'Code'}, {'id': 'custom.width', 'value': 120}]}, {'matcher': {'id': 'byName', 'options': 'trade_date'}, 'properties': [{'id': 'displayName', 'value': 'Date'}, {'id': 'custom.minWidth', 'value': 56}]}, {'matcher': {'id': 'byName', 'options': 'close'}, 'properties': [{'id': 'displayName', 'value': 'Close'}, {'id': 'decimals', 'value': 2}, {'id': 'custom.minWidth', 'value': 84}]}, {'matcher': {'id': 'byName', 'options': 'ma20'}, 'properties': [{'id': 'displayName', 'value': 'MA20'}, {'id': 'decimals', 'value': 2}, {'id': 'custom.minWidth', 'value': 84}]}, {'matcher': {'id': 'byName', 'options': 'position'}, 'properties': [{'id': 'displayName', 'value': 'Price vs MA20'}, {'id': 'custom.minWidth', 'value': 74}]}, {'matcher': {'id': 'byName', 'options': 'ma20_direction'}, 'properties': [{'id': 'displayName', 'value': 'MA20 direction'}, {'id': 'custom.minWidth', 'value': 76}]}, {'matcher': {'id': 'byName', 'options': 'signal'}, 'properties': [{'id': 'displayName', 'value': 'Signal'}, {'id': 'custom.cellOptions', 'value': {'type': 'color-background'}}, {'id': 'mappings', 'value': [{'type': 'value', 'options': {'偏多': {'color': 'red', 'index': 0}, '偏空': {'color': 'green', 'index': 1}, '整理': {'color': 'gray', 'index': 2}, '資料不足': {'color': 'transparent', 'index': 3}}}]}, {'id': 'custom.minWidth', 'value': 74}]}]}

PANEL_TAIPEI_DESCRIPTION = "Times are Taipei time (UTC+8); Grafana's time picker shows this zone as CST."
DASHBOARD_TAIPEI_DESCRIPTION = "Delayed Taiwan stock data for demonstration. Times are Taipei time (UTC+8); Grafana's time picker shows this zone as CST."
KLINE_V011_SQL = "WITH bars AS (SELECT trade_date, open, high, low, close, avg(close) OVER (ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) AS ma5, avg(close) OVER (ORDER BY trade_date ROWS BETWEEN 9 PRECEDING AND CURRENT ROW) AS ma10, avg(close) OVER (ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20, avg(close) OVER (ORDER BY trade_date ROWS BETWEEN 59 PRECEDING AND CURRENT ROW) AS ma60, row_number() OVER (ORDER BY trade_date) AS n FROM daily_bar WHERE code = ${code:sqlstring}) SELECT to_char(bars.trade_date, 'YYYY-MM-DD') AS trade_date, open, high, low, close, CASE WHEN n >= 5 THEN ma5 END AS ma5, CASE WHEN n >= 10 THEN ma10 END AS ma10, CASE WHEN n >= 20 THEN ma20 END AS ma20, CASE WHEN n >= 60 THEN ma60 END AS ma60 FROM bars WHERE $__timeFilter(bars.trade_date) ORDER BY bars.trade_date"
PANEL_2_SQL = "SELECT trade_date AS time, foreign_net, trust_net, dealer_net FROM inst_flow WHERE code=${code:sqlstring} ORDER BY trade_date"
PANEL_3_SQL = "SELECT DISTINCT ON (v.code) v.code || CASE WHEN t.name IS NOT NULL AND t.name <> v.code THEN ' ' || t.name ELSE '' END AS code, to_char(v.trade_date, 'MM/DD') AS trade_date, v.pe, v.dividend_yield, v.pb FROM valuation v LEFT JOIN ticker t ON t.code = v.code ORDER BY v.code, v.trade_date DESC"
PANEL_FLOWS_DESCRIPTION = "Times are Taipei time (UTC+8); Grafana's time picker shows this zone as CST. Flows start with the first daily run; the backfill loads prices only."
UNCHANGED_MAPPING = [{"type": "value", "options": {"0": {"color": "text", "index": 0}}}]
VALUATION_FIELD_CONFIG = {
    "defaults": {"custom": {"minWidth": 50, "wrapText": True}},
    "overrides": [
        {"matcher": {"id": "byName", "options": "code"}, "properties": [{"id": "displayName", "value": "Code"}, {"id": "custom.width", "value": 108}]},
        {"matcher": {"id": "byName", "options": "trade_date"}, "properties": [{"id": "displayName", "value": "Date"}]},
        {"matcher": {"id": "byName", "options": "pe"}, "properties": [{"id": "displayName", "value": "P/E"}]},
        {"matcher": {"id": "byName", "options": "dividend_yield"}, "properties": [{"id": "displayName", "value": "Yield"}, {"id": "unit", "value": "percent"}, {"id": "decimals", "value": 2}]},
        {"matcher": {"id": "byName", "options": "pb"}, "properties": [{"id": "displayName", "value": "P/B"}]},
    ],
}


def live_tile_problems(dashboard) -> list[str]:
    problems = []
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    for panel in dashboard["panels"]:
        if panel.get("datasource", {}).get("type") != "prometheus":
            continue
        for target in panel.get("targets", []):
            if target.get("instant") is not True or target.get("range") is not False:
                problems.append(f"panel {panel['id']} target must be instant and not range")
            expr = target.get("expr", "")
            if expr.count("(") != expr.count(")"):
                problems.append(f"panel {panel['id']} target expression has unbalanced parentheses")
    for panel_id, metric in ((4, "tw_stock_last_price"), (5, "tw_stock_change_percent")):
        expected = f'max by (code) (last_over_time({metric}{{code="$code"}}[3d]) and (max_over_time(timestamp({metric}{{code="$code"}})[3d:15s]) == on (code) group_left () max by (code) (max_over_time(timestamp({metric}{{code="$code"}})[3d:15s]))))'
        if panels[panel_id]["targets"][0].get("expr") != expected:
            problems.append(f"panel {panel_id} has the wrong expression")
    if panels[6]["targets"][0].get("expr") != "max(tw_stock_market_open)":
        problems.append("panel 6 has the wrong expression")
    return problems


def _overrides_by_name(panel):
    return {o["matcher"]["options"]: o["properties"] for o in panel.get("fieldConfig", {}).get("overrides", [])}


def _disjoint(panels):
    for i, left in enumerate(panels):
        a = left["gridPos"]
        for right in panels[i + 1:]:
            b = right["gridPos"]
            if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]:
                return False
    return True


def test_dashboard():
    dashboard=pathlib.Path("dashboards/tw-stock-demo.json").read_text()
    assert "'$code'" not in dashboard and "${code:sqlstring}" in dashboard
    d=json.loads(dashboard)
    uids=set()
    def walk(x):
        if isinstance(x,dict):
            ds=x.get("datasource")
            if isinstance(ds,dict) and "uid" in ds: uids.add(ds["uid"])
            for v in x.values():walk(v)
        elif isinstance(x,list):
            for v in x:walk(v)
    walk(d)
    assert uids<={"tw-stock-pg","prometheus"}
    assert any(p["type"]=="volkovlabs-echarts-panel" for p in d["panels"])
    assert any(v["name"]=="code" for v in d["templating"]["list"])


def test_manifest_build_and_invariants():
    cmd=shutil.which("kustomize")
    if cmd: out=subprocess.check_output([cmd,"build","."],text=True)
    elif shutil.which("kubectl"): out=subprocess.check_output(["kubectl","kustomize","."],text=True)
    else: pytest.skip("neither kustomize nor kubectl is installed")
    yaml=pytest.importorskip("yaml")
    docs=[d for d in yaml.safe_load_all(out) if d]
    assert docs
    for d in docs:
        if d["kind"]!="Namespace": assert d["metadata"].get("namespace")=="stock-demo"
        assert d["kind"] not in {"Secret","ClusterRole"}
        def inspect(x):
            if isinstance(x,dict):
                if "image" in x: assert "@sha256:" in x["image"]
                if "containers" in x:
                    for c in x["containers"]+x.get("initContainers",[]):
                        sc=c.get("securityContext",{}); assert sc.get("runAsNonRoot") is True
                        assert c.get("resources",{}).get("limits")
                for v in x.values():inspect(v)
            elif isinstance(x,list):
                for v in x:inspect(v)
        inspect(d)
    cm=next(d for d in docs if d["kind"]=="ConfigMap" and d["metadata"]["name"].startswith("stock-demo-app"))
    source_files={"__init__.py":"stockdemo/__init__.py", "config.py":"stockdemo/config.py", "parse.py":"stockdemo/parse.py", "fetch.py":"stockdemo/fetch.py", "export.py":"stockdemo/export.py", "live.py":"stockdemo/live.py", "schema.sql":"sql/schema.sql", "load.sql":"sql/load.sql"}
    for key,path in source_files.items():
        assert cm["data"][key].encode()==pathlib.Path(path).read_bytes()
    taiex_cm=next(d for d in docs if d["kind"]=="ConfigMap" and d["metadata"]["name"]=="tw-stock-taiex-dashboard")
    assert taiex_cm["metadata"]["labels"]["grafana_dashboard"]=="1"
    assert "tw-stock-taiex.json" in taiex_cm["data"]
    assert not pathlib.Path("deploy/app").exists()
    postgres=pathlib.Path("deploy/postgres.yaml").read_text()
    assert "name: PGDATA, value: /var/lib/postgresql/data/pgdata" in postgres
    pod_manifests=[p for p in pathlib.Path("deploy").glob("*.yaml") if p.name!="namespace.yaml"]
    assert pod_manifests
    for manifest in pod_manifests:
        assert "automountServiceAccountToken: false" in manifest.read_text()


def test_hub_ready_assets():
    cmd=shutil.which("kustomize")
    if cmd: out=subprocess.check_output([cmd,"build","."],text=True)
    elif shutil.which("kubectl"): out=subprocess.check_output(["kubectl","kustomize","."],text=True)
    else: pytest.skip("neither kustomize nor kubectl is installed")
    yaml=pytest.importorskip("yaml")
    docs=[d for d in yaml.safe_load_all(out) if d]
    dashboard=next(d for d in docs if d["kind"]=="ConfigMap" and d["metadata"]["name"]=="tw-stock-demo-dashboard-v2")
    assert dashboard["metadata"]["labels"]["grafana_dashboard"]=="1"
    assert dashboard["data"]["tw-stock-demo-v2.json"].encode()==pathlib.Path("dashboards/tw-stock-demo.json").read_bytes()
    assert not any(d["kind"]=="ConfigMap" and d["metadata"]["name"]=="tw-stock-demo-dashboard" for d in docs)
    assert all("tw-stock-demo.json" not in d.get("data", {}) for d in docs if d["kind"]=="ConfigMap")
    app=next(d for d in docs if d["kind"]=="ConfigMap" and d["metadata"]["name"].startswith("stock-demo-app"))
    assert app["data"]["roles.sql"].encode()==pathlib.Path("sql/roles.sql").read_bytes()
    jobs=pathlib.Path("deploy/jobs.yaml").read_text()
    raw=list(yaml.safe_load_all(jobs))
    cron,job=raw
    cron_container=cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    job_container=job["spec"]["template"]["spec"]["containers"][0]
    for manifest,container in ((cron,cron_container),(job,job_container)):
        assert any(e["name"]=="GRAFANA_RO_PASSWORD" and e["valueFrom"]["secretKeyRef"]=={"name":"stock-demo-pg","key":"grafana_password","optional":True} for e in container["env"])
        script=container["command"][2]
        assert script.count("GRAFANA_RO_PASSWORD")==1
        assert '[ -n "$GRAFANA_RO_PASSWORD" ]' in script
        assert "PASSWORD=" not in script and "-v ro_password" not in script and " -c " not in script
        assert [script.index(f"-f /app/{f}") for f in ("schema.sql","roles.sql","load.sql")] == sorted(script.index(f"-f /app/{f}") for f in ("schema.sql","roles.sql","load.sql"))
        pod_spec = manifest["spec"]["jobTemplate"]["spec"]["template"]["spec"] if manifest["kind"] == "CronJob" else manifest["spec"]["template"]["spec"]
        app_volume = next(v for v in pod_spec["volumes"] if v["name"] == "app")
        assert {"key": "roles.sql", "path": "roles.sql"} in app_volume["configMap"]["items"]
    assert type(job["spec"].get("backoffLimit")) is int and job["spec"]["backoffLimit"] == 0
    assert type(cron["spec"]["jobTemplate"]["spec"].get("backoffLimit")) is int and cron["spec"]["jobTemplate"]["spec"]["backoffLimit"] == 0
    assert job["spec"]["activeDeadlineSeconds"] == 1800
    assert "argocd.argoproj.io/hook" not in cron["metadata"].get("annotations",{})
    assert job["metadata"]["annotations"]["argocd.argoproj.io/hook"]=="Sync"
    assert job["metadata"]["annotations"]["argocd.argoproj.io/hook-delete-policy"]=="HookSucceeded,BeforeHookCreation"
    for d in docs:
        kind,name=d["kind"],d["metadata"].get("name")
        wave="0" if (kind,name) in {("Service","stock-demo-pg"),("StatefulSet","stock-demo-pg")} else "1" if name in {"stock-demo-daily","stock-demo-backfill","stock-demo-live"} else None
        if wave is not None: assert d["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"]==wave
    pg=next(d for d in docs if d["kind"]=="StatefulSet")
    probe=pg["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]
    assert probe["exec"]["command"]==["pg_isready","-h","127.0.0.1","-U","stockdemo","-d","stockdemo"] and probe["periodSeconds"]==5


def test_deploy_yaml_has_no_duplicate_keys():
    yaml=pytest.importorskip("yaml")

    class StrictLoader(yaml.SafeLoader):
        pass

    def construct_mapping(loader,node,deep=False):
        keys=[loader.construct_object(k,deep=deep) for k,_ in node.value]
        duplicates=sorted({k for k in keys if keys.count(k)>1})
        assert not duplicates, f"duplicate keys {duplicates} at line {node.start_mark.line+1}"
        return yaml.SafeLoader.construct_mapping(loader,node,deep)

    StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,construct_mapping)
    for manifest in sorted(pathlib.Path("deploy").glob("*.yaml"))+[pathlib.Path("kustomization.yaml")]:
        list(yaml.load_all(manifest.read_text(),Loader=StrictLoader))


def test_dashboard_v004a_features():
    d = json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    assert d["uid"] == "tw-stock-demo"
    assert d["time"] == {"from": "now-6M", "to": "now"}
    assert d["timezone"] == "Asia/Taipei" and d["graphTooltip"] == 1
    panels = {p["id"]: p for p in d["panels"]}
    assert len(panels) == len(d["panels"])
    candle = panels[1]
    assert candle["title"] == "K-line ${code:text}"
    assert candle["type"] == "volkovlabs-echarts-panel"
    assert candle["fieldConfig"] == {"defaults": {}, "overrides": []}
    sql = candle["targets"][0]["rawSql"]
    import re
    windows = {name: int(n) for n, name in re.findall(r"ROWS BETWEEN (\d+) PRECEDING AND CURRENT ROW\) AS (ma\d+)", sql)}
    assert windows == {"ma5": 4, "ma10": 9, "ma20": 19, "ma60": 59}
    assert "WHERE $__timeFilter(bars.trade_date)" in sql
    assert not any(a["name"] == "Low" for a in d["annotations"]["list"])

    assert live_tile_problems(d) == []
    bad = json.loads(json.dumps(d))
    next(p for p in bad["panels"] if p["id"] == 4)["targets"][0].pop("instant")
    assert live_tile_problems(bad)
    bad = json.loads(json.dumps(d))
    next(p for p in bad["panels"] if p["id"] == 5)["targets"][0]["expr"] = 'max by (code) (last_over_time(tw_stock_change_percent{code="$code"}[3d]))'
    assert live_tile_problems(bad)
    bad = json.loads(json.dumps(d))
    panel4_expr = next(p for p in bad["panels"] if p["id"] == 4)["targets"][0]["expr"]
    next(p for p in bad["panels"] if p["id"] == 4)["targets"][0]["expr"] = panel4_expr[:-1]
    assert live_tile_problems(bad)
    for panel_id in (4, 5, 6):
        assert panels[panel_id]["options"]["graphMode"] == "none"
        assert panels[panel_id]["options"]["textMode"] == "value"
        assert panels[panel_id]["options"]["reduceOptions"]["calcs"] == ["lastNotNull"]
    assert panels[4]["fieldConfig"]["defaults"]["decimals"] == 2
    assert panels[4]["options"]["colorMode"] == "none"
    assert panels[5]["fieldConfig"]["defaults"]["decimals"] == 2
    assert panels[5]["options"]["colorMode"] == "value"
    assert panels[6]["options"]["colorMode"] == "value"
    assert panels[5]["fieldConfig"]["defaults"]["unit"] == "percent"
    assert panels[5]["fieldConfig"]["defaults"]["thresholds"]["steps"] == [{"color": "green", "value": None}, {"color": "red", "value": 0}]
    assert panels[6]["fieldConfig"]["defaults"]["mappings"][0]["options"] == {"0": {"text": "Closed", "color": "gray"}, "1": {"text": "Open", "color": "red"}}
    assert "AS __text" in d["templating"]["list"][0]["query"] and "AS __value" in d["templating"]["list"][0]["query"]

    expected_grid = {8:{"x":0,"y":0,"w":24,"h":8},9:{"x":0,"y":8,"w":24,"h":6},1:{"x":0,"y":14,"w":16,"h":9},7:{"x":0,"y":23,"w":16,"h":6},2:{"x":16,"y":14,"w":8,"h":15},3:{"x":0,"y":29,"w":8,"h":12},4:{"x":8,"y":29,"w":6,"h":5},5:{"x":14,"y":29,"w":6,"h":5},6:{"x":20,"y":29,"w":4,"h":5},11:{"x":8,"y":34,"w":16,"h":3},10:{"x":0,"y":41,"w":24,"h":15}}
    for panel_id, grid in expected_grid.items():
        assert panels[panel_id]["gridPos"] == grid
    assert _disjoint(d["panels"])
    overlapping = json.loads(json.dumps(d["panels"][:2]))
    overlapping[1]["gridPos"] = dict(overlapping[0]["gridPos"])
    assert not _disjoint(overlapping)


def test_dashboard_v005_polish():
    d = json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    panels = {panel["id"]: panel for panel in d["panels"]}
    postgres_panels = [panel for panel in d["panels"] if panel.get("datasource", {}).get("uid") == "tw-stock-pg"]
    assert {panel["id"] for panel in postgres_panels} == {1, 7, 2, 3, 8, 9, 10, 11}
    for panel in postgres_panels:
        for target in panel["targets"]:
            assert target.get("rawQuery") is True and target.get("format") == "table"
    assert not any(annotation["name"] == "Low" for annotation in d["annotations"]["list"])
    assert panels[3]["targets"][0]["rawSql"] == PANEL_3_SQL
    assert panels[2]["targets"][0]["rawSql"] == PANEL_2_SQL
    assert panels[2]["fieldConfig"]["defaults"]["unit"] == "locale"
    assert panels[7]["fieldConfig"] == {"defaults": {}, "overrides": []}
    assert panels[4]["fieldConfig"]["defaults"]["unit"] == "currency:financial:NT$"
    assert panels[1]["fieldConfig"] == {"defaults": {}, "overrides": []}
    assert "unit" not in panels[6]["fieldConfig"]["defaults"]
    assert panels[3]["fieldConfig"] == VALUATION_FIELD_CONFIG
    assert "transformations" not in panels[3] and "options" not in panels[3]
    for panel_id in (1, 7):
        assert panels[panel_id]["description"] == PANEL_TAIPEI_DESCRIPTION
    assert panels[2]["description"] == PANEL_FLOWS_DESCRIPTION
    assert d["description"] == DASHBOARD_TAIPEI_DESCRIPTION
    assert {panel_id: panels[panel_id]["title"] for panel_id in (1, 7, 2, 3, 8, 9, 10, 11)} == {1: "K-line ${code:text}", 7: "Volume (張)", 2: "Institutional net flows", 3: "Valuation", 8: "TAIEX 加權指數", 9: "TAIEX turnover (億元)", 10: "均線趨勢 (MA20)", 11: "均線趨勢 ${code:text}"}
    assert d["title"] == "Taiwan Stock Demo — delayed data for demonstration"


def test_dashboard_v005_ma_and_unchanged():
    d = json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    panels = {panel["id"]: panel for panel in d["panels"]}
    assert "ROWS BETWEEN 59 PRECEDING AND CURRENT ROW" in panels[1]["targets"][0]["rawSql"]
    assert panels[5]["fieldConfig"]["defaults"]["mappings"] == UNCHANGED_MAPPING

def test_echarts_panel_sql_contracts():
    main=json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    shared=json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    panels={p["id"]:p for p in main["panels"]}
    shared_panels={p["id"]:p for p in shared["panels"]}
    taiex_sql=KLINE_V011_SQL.replace("daily_bar", "index_bar").replace("${code:sqlstring}", "'TAIEX'")
    turnover_sql="SELECT to_char(trade_date, 'YYYY-MM-DD') AS trade_date, CASE WHEN close >= open THEN value / 100000000.0 END AS up_value, CASE WHEN close < open THEN value / 100000000.0 END AS down_value FROM index_bar WHERE code = 'TAIEX' AND $__timeFilter(trade_date) ORDER BY index_bar.trade_date"
    assert panels[1]["targets"][0]["rawSql"] == KLINE_V011_SQL
    assert panels[7]["targets"][0]["rawSql"] == "SELECT to_char(trade_date, 'YYYY-MM-DD') AS trade_date, CASE WHEN close >= open THEN volume / 1000.0 END AS up_volume, CASE WHEN close < open THEN volume / 1000.0 END AS down_volume FROM daily_bar WHERE code = ${code:sqlstring} AND $__timeFilter(trade_date) ORDER BY daily_bar.trade_date"
    assert panels[8]["targets"][0]["rawSql"] == taiex_sql
    assert panels[9]["targets"][0]["rawSql"] == turnover_sql
    assert shared_panels[1]["targets"][0]["rawSql"] == taiex_sql
    assert shared_panels[2]["targets"][0]["rawSql"] == turnover_sql
    for panel_id in (8,9):
        assert "${code" not in panels[panel_id]["targets"][0]["rawSql"]
        assert panels[panel_id]["description"] == ("Times are Taipei time (UTC+8); Grafana's time picker shows this zone as CST. TAIEX in index points, not NT$; the code picker does not change it." if panel_id == 8 else "Times are Taipei time (UTC+8); Grafana's time picker shows this zone as CST. Market turnover in 億元 (100 million NT$); red on up days, green on down days.")
    assert [p["id"] for p in main["panels"]][-4:] == [8,9,10,11]


def test_echarts_panel_contracts():
    main=json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    shared=json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    scripts={name:pathlib.Path("dashboards/echarts",name).read_text().rstrip() for name in ("kline.js","bars.js")}
    assert not any(a["name"]=="Low" for a in main["annotations"]["list"])
    for dashboard,ids in ((main,{1:"kline.js",7:"bars.js",8:"kline.js",9:"bars.js"}),(shared,{1:"kline.js",2:"bars.js"})):
        panels={p["id"]:p for p in dashboard["panels"]}
        for panel_id,script in ids.items():
            panel=panels[panel_id]
            assert panel["type"]=="volkovlabs-echarts-panel"
            assert panel["options"]=={"renderer":"canvas","editorMode":"code","getOption":scripts[script]}
            assert panel["fieldConfig"]=={"defaults":{},"overrides":[]}
            sql=panel["targets"][0]["rawSql"]
            assert "AS trade_date" in sql and "$__timeFilter" in sql and "ORDER BY" in sql
            assert "NT$" not in panel["options"]["getOption"]
    assert "type: 'category'" in scripts["kline.js"] and "type: 'category'" in scripts["bars.js"]
    assert "type: 'time'" not in scripts["kline.js"]+scripts["bars.js"]
    assert "markPoint" in scripts["kline.js"]


def test_dashboard_v009b_ma_lines_no_points():
    scripts=pathlib.Path("dashboards/echarts/kline.js").read_text()
    assert scripts.count("showSymbol: false")==1


def test_dashboard_v009_trend():
    d=json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    panels={p["id"]:p for p in d["panels"]}
    table,tile=panels[10],panels[11]
    assert table["type"]=="table" and table["targets"][0]["rawSql"]==TREND_SQL and table["fieldConfig"]==TREND_FIELD_CONFIG
    assert table["gridPos"]=={"x":0,"y":41,"w":24,"h":15} and table["title"]=="均線趨勢 (MA20)"
    assert table["options"]=={"showHeader":True,"frozenColumns":{"left":1}}
    assert table["description"]=="Rule of thumb on the 20-day moving average (月線): price above a rising MA20 = 偏多 (may rise); price below a falling MA20 = 偏空 (may fall); anything else = 整理. MA20 direction compares today's MA20 with 5 trading days earlier; a signal needs 25 bars. Demo, not investment advice."
    assert tile["type"]=="stat" and tile["targets"][0]["rawSql"]==TREND_TILE_SQL
    assert tile["fieldConfig"]=={"defaults":{"mappings":SIGNAL_MAPPINGS},"overrides":[]}
    assert tile["options"]=={"reduceOptions":{"values":False,"calcs":["lastNotNull"],"fields":"/^signal$/"},"textMode":"value","colorMode":"background","graphMode":"none","justifyMode":"center"}
    assert tile["gridPos"]=={"x":8,"y":34,"w":16,"h":3} and tile["title"]=="均線趨勢 ${code:text}"
    assert tile["description"]=="The selected stock's MA20 signal: 偏多 = price above a rising MA20, 偏空 = price below a falling MA20, otherwise 整理; needs 25 bars. Demo, not investment advice."
    assert all("not investment advice" in p["description"] for p in (table,tile))
    assert "unit" not in json.dumps([table["fieldConfig"],tile["fieldConfig"]])
    assert [p["id"] for p in d["panels"]][-2:]==[10,11]


def test_taiex_share_dashboard_contract():
    main = json.loads(pathlib.Path("dashboards/tw-stock-demo.json").read_text())
    shared = json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    ds = {"type": "grafana-postgresql-datasource", "uid": "tw-stock-pg"}
    assert shared["uid"] == "tw-stock-taiex"
    assert shared["title"] == "加權指數 TAIEX — delayed data for demonstration"
    assert shared["description"] == "TAIEX daily K-line, turnover, an MA5 trend signal with its reasons, and six signals with past hit rates. Delayed data; demo, not investment advice."
    assert shared["time"] == {"from": "now-6M", "to": "now"}
    assert shared["refresh"] == "1m" and shared["timezone"] == "Asia/Taipei"
    assert shared["graphTooltip"] == 1 and shared["schemaVersion"] == 41
    assert shared["templating"] == {"list": []} and shared["annotations"] == {"list": []}
    assert shared["tags"] == ["tw-stock-demo"]
    assert [p["id"] for p in shared["panels"]] == [1, 2, 3, 4, 5]
    assert {p["id"]: p["gridPos"] for p in shared["panels"]} == {1:{"x":0,"y":0,"w":24,"h":9},2:{"x":0,"y":9,"w":24,"h":6},3:{"x":0,"y":15,"w":10,"h":14},4:{"x":10,"y":15,"w":14,"h":14},5:{"x":0,"y":29,"w":24,"h":18}}
    assert _disjoint(shared["panels"])
    for panel in shared["panels"]:
        assert panel["datasource"] == ds
        for target in panel["targets"]:
            assert target["datasource"] == ds and target["refId"] == "A"
    assert all(not isinstance(v, dict) or v.get("type") == ds["type"] for v in _walk_dicts(shared) if "type" in v and "uid" in v)

    main_panels = {p["id"]: p for p in main["panels"]}
    for shared_id, main_id in ((1, 8), (2, 9)):
        left = dict(next(p for p in shared["panels"] if p["id"] == shared_id))
        right = dict(main_panels[main_id])
        for panel in (left, right):
            panel.pop("id")
            panel.pop("gridPos")
        if shared_id == 1:
            left.pop("description")
            right.pop("description")
        assert left == right

    for panel in main["panels"]:
        for target in panel.get("targets", []):
            assert "datasource" in target and isinstance(target["datasource"], dict)
            assert target["datasource"] == panel["datasource"] and target["refId"] == "A"
    assert not any(a["name"] == "Low" for a in main["annotations"]["list"])

    sql10 = shared["panels"][3]["targets"][0]["rawSql"]
    for query in (sql10,):
        assert "FROM index_bar WHERE code = 'TAIEX'" in query
        assert "ROWS BETWEEN 4 PRECEDING AND CURRENT ROW" in query
        assert "lag(ma5, 1)" in query and "to_char(trade_date, 'MM/DD')" in query
        assert all(x not in query for x in ("daily_bar","inst_flow","valuation","ticker","prometheus","$code"))
        assert query.index("FROM s") < query.index("LIMIT")
        assert "ORDER BY s.trade_date DESC LIMIT 10" in query and "YYYY-MM-DD" not in query
    assert "LIMIT 10" in sql10 and "$" not in sql10



def test_taiex_recent_trading_days_field_config():
    shared = json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    panel = next(p for p in shared["panels"] if p["id"] == 4)
    mappings = [{"type": "value", "options": {"偏多": {"color": "red", "index": 0}, "偏空": {"color": "green", "index": 1}, "整理": {"color": "gray", "index": 2}, "資料不足": {"color": "transparent", "index": 3}}}]
    expected = {"defaults": {"custom": {"minWidth": 50, "wrapText": True, "wrapHeaderText": True}}, "overrides": [
        {"matcher": {"id": "byName", "options": "trade_date"}, "properties": [{"id": "displayName", "value": "Date"}, {"id": "custom.width", "value": 56}]},
        {"matcher": {"id": "byName", "options": "close"}, "properties": [{"id": "displayName", "value": "Close"}, {"id": "decimals", "value": 2}, {"id": "unit", "value": "locale"}, {"id": "custom.minWidth", "value": 86}]},
        {"matcher": {"id": "byName", "options": "ma5"}, "properties": [{"id": "displayName", "value": "MA5"}, {"id": "decimals", "value": 2}, {"id": "unit", "value": "locale"}, {"id": "custom.minWidth", "value": 86}]},
        {"matcher": {"id": "byName", "options": "position"}, "properties": [{"id": "displayName", "value": "Price vs MA5"}, {"id": "custom.minWidth", "value": 74}]},
        {"matcher": {"id": "byName", "options": "ma5_direction"}, "properties": [{"id": "displayName", "value": "MA5 direction"}, {"id": "custom.minWidth", "value": 76}]},
        {"matcher": {"id": "byName", "options": "signal"}, "properties": [{"id": "displayName", "value": "Signal"}, {"id": "custom.cellOptions", "value": {"type": "color-background"}}, {"id": "mappings", "value": mappings}, {"id": "custom.minWidth", "value": 74}]},
    ]}
    assert panel["fieldConfig"] == expected
    assert panel["options"] == {"showHeader": True, "frozenColumns": {"left": 1}}
    assert len(panel["fieldConfig"]["overrides"]) == 6

def test_tables_fit_phone_or_freeze_first_column():
    dashboards = [json.loads(pathlib.Path(path).read_text()) for path in ("dashboards/tw-stock-demo.json", "dashboards/tw-stock-taiex.json")]
    panels = {(dashboard["uid"], panel["id"]): panel for dashboard in dashboards for panel in dashboard["panels"] if panel["type"] == "table"}
    columns = {("tw-stock-demo", 3): ("code", "trade_date", "pe", "dividend_yield", "pb"), ("tw-stock-demo", 10): ("code", "trade_date", "close", "ma20", "position", "ma20_direction", "signal"), ("tw-stock-taiex", 3): ("item", "text"), ("tw-stock-taiex", 4): ("trade_date", "close", "ma5", "position", "ma5_direction", "signal"), ("tw-stock-taiex", 5): ("signal", "reading", "bull_rate", "bear_rate")}
    assert set(columns) == set(panels)
    for key, names in columns.items():
        panel = panels[key]
        config = panel["fieldConfig"]
        overrides = config.get("overrides", [])
        assert all(o["matcher"]["id"] == "byName" for o in overrides)
        actual_names = [o["matcher"]["options"] for o in overrides if o["matcher"]["id"] == "byName"]
        assert actual_names == list(names)
        by_name = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]} for o in overrides if o["matcher"]["id"] == "byName"}
        defaults = config.get("defaults", {}).get("custom", {})
        fixed = 0
        mins = []
        for name in names:
            custom = by_name.get(name, {})
            if "custom.width" in custom:
                fixed += custom["custom.width"]
            else:
                mins.append(custom.get("custom.minWidth", defaults.get("minWidth", 150)))
        auto_count = len(mins)
        rendered = fixed + sum(max(width, (352 - fixed) / auto_count) for width in mins) if auto_count else fixed
        left = panel.get("options", {}).get("frozenColumns", {}).get("left")
        frozen = type(left) is int and left == 1
        first = by_name.get(names[0], {}).get("custom.width")
        assert rendered <= 352 + 1e-9 or (frozen and isinstance(first, (int, float)) and not isinstance(first, bool) and 0 < first <= 176)


def _walk_dicts(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk_dicts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_dicts(item)


def test_taiex_scorecard_panel_contract():
    shared=json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    p=shared["panels"][4]
    assert p["type"]=="table" and p["title"]=="多空訊號與過去準確率 (加權指數) — 僅供參考"
    assert p["gridPos"]=={"x":0,"y":29,"w":24,"h":18}
    assert p["description"] == '過去統計，不代表未來走勢；僅供示範，非投資建議。訊號：收盤 vs MA5（收盤在5日均線上/下）；MA5 vs MA20（5日均線在20日均線上/下）；MA5 方向（5日均線往上/往下）；價量配合（漲/跌且成交金額大於前5日均額）；KD(9,3,3)（K>D且K<80 偏多，K<D且K>20 偏空）；RSI (14)（50–70 偏多，30–50 偏空）。隔日上漲 = 該訊號偏多的日子裡，下一個交易日收盤上漲的比例；隔日下跌 = 該訊號偏空的日子裡，下一個交易日收盤下跌的比例；n = 計入天數，每邊至少 30 天才顯示。合計列算全部日子，是同期大盤本身的漲跌比例，可作比較基準；整理列算該情況的日子。整理（回檔）＝收盤在均線下但均線仍上升；整理（反彈）＝收盤在均線上但均線仍下降。Past statistics, not a forecast. Demo, not investment advice.'
    assert p["datasource"] == {"type":"grafana-postgresql-datasource","uid":"tw-stock-pg"}
    assert p["targets"][0]["datasource"] == p["datasource"] and p["targets"][0]["refId"] == "A"
    assert p["targets"][0]["rawQuery"] is True and p["targets"][0]["format"]=="table"
    assert len(p["fieldConfig"]["overrides"]) == 4
    assert all(len(o["properties"]) == len({x["id"] for x in o["properties"]}) for o in p["fieldConfig"]["overrides"])
    assert all(override["matcher"]["id"] == "byName" for override in p["fieldConfig"]["overrides"])
    overrides={x["matcher"]["options"]:x["properties"] for x in p["fieldConfig"]["overrides"]}
    assert {k:next(v["value"] for v in props if v["id"]=="displayName") for k,props in overrides.items()} == {"signal":"訊號","reading":"今日","bull_rate":"隔日上漲","bear_rate":"隔日下跌"}
    assert p["fieldConfig"]["defaults"]=={"custom":{"minWidth":50,"wrapText":True}}
    assert {k:{x["id"] for x in v} for k,v in overrides.items()}=={"signal":{"displayName"},"reading":{"displayName","custom.cellOptions","mappings","thresholds"},"bull_rate":{"displayName"},"bear_rate":{"displayName"}}
    assert p.get("options",{})=={}
    reading=overrides["reading"]
    assert next(x["value"] for x in reading if x["id"]=="custom.cellOptions")=={"type":"color-background"}
    assert next(x["value"] for x in reading if x["id"]=="thresholds")=={"mode":"absolute","steps":[{"color":"transparent","value":None}]}
    assert next(x["value"] for x in reading if x["id"]=="mappings")==[{"type":"value","options":{"偏多":{"color":"red","index":0},"偏空":{"color":"green","index":1},"中性":{"color":"gray","index":2},"資料不足":{"color":"transparent","index":3}}}]
    sql=p["targets"][0]["rawSql"]
    assert "FROM index_bar" in sql and "WITH RECURSIVE" in sql
    assert all(x not in sql for x in ("$","daily_bar","inst_flow","valuation","ticker","prometheus"))
    assert "預測" not in pathlib.Path("dashboards/tw-stock-taiex.json").read_text()
    assert "買" not in pathlib.Path("dashboards/tw-stock-taiex.json").read_text()
    assert "賣" not in pathlib.Path("dashboards/tw-stock-taiex.json").read_text()
    assert sql.endswith("ORDER BY sort_key") and "THEN 8 WHEN" not in sql


def test_taiex_explanation_panel_contract():
    d=json.loads(pathlib.Path("dashboards/tw-stock-taiex.json").read_text())
    p=next(x for x in d["panels"] if x["id"]==3)
    assert p["type"]=="table" and p["options"]=={"showHeader":False}
    assert p["fieldConfig"]["defaults"]=={}
    assert len(p["fieldConfig"]["overrides"]) == 2
    overrides={x["matcher"]["options"]:x["properties"] for x in p["fieldConfig"]["overrides"]}
    assert set(overrides)=={"item","text"}
    assert overrides["item"] == [{"id": "custom.width", "value": 56}]
    assert all(item["matcher"]=={"id":"byName","options":name} for name,item in zip(("item","text"),p["fieldConfig"]["overrides"]))
    assert len(overrides["text"]) == 4
    assert overrides["text"][0]=={"id":"custom.wrapText","value":True}
    assert overrides["text"][1]=={"id":"custom.cellOptions","value":{"type":"color-background"}}
    assert overrides["text"][2]=={"id":"mappings","value":[{"type":"value","options":{"偏多":{"color":"red","index":0},"偏空":{"color":"green","index":1},"整理（回檔）":{"color":"gray","index":2},"整理（反彈）":{"color":"gray","index":3},"整理":{"color":"gray","index":4},"資料不足":{"color":"transparent","index":5}}}]}
    assert overrides["text"][3]=={"id":"thresholds","value":{"mode":"absolute","steps":[{"color":"transparent","value":None}]}}
    assert p["description"]=="5日均線訊號：收盤在均線上且均線上升為偏多，收盤在均線下且均線下降為偏空，其餘為整理。均線升降只看今天收盤與5個交易日前移出的收盤誰高。過去統計不代表未來；僅供示範，非投資建議。"
    sql=p["targets"][0]["rawSql"]
    assert "FROM index_bar" in sql
    assert all(token not in sql for token in ("$","daily_bar","inst_flow","valuation","ticker","prometheus"))
    assert sql.count("'FM999,999,990.000'")==4
    assert sql.count("'FM999,999,990.00'")==6
    assert sql.count("'FM999,999,990'")==6
    assert sql.count("樣本不足")==1 and "total<30" not in sql and "total < 30" not in sql
    assert "lag(close,5)" in sql and "FMMM/FMDD" in sql
