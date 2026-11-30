import json, pathlib, subprocess, shutil
import pytest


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
    assert any(p["type"]=="candlestick" for p in d["panels"])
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
    assert not pathlib.Path("deploy/app").exists()
    postgres=pathlib.Path("deploy/postgres.yaml").read_text()
    assert "name: PGDATA, value: /var/lib/postgresql/data/pgdata" in postgres
    pod_manifests=[p for p in pathlib.Path("deploy").glob("*.yaml") if p.name!="namespace.yaml"]
    assert pod_manifests
    for manifest in pod_manifests:
        assert "automountServiceAccountToken: false" in manifest.read_text()
