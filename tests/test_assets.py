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


def test_hub_ready_assets():
    cmd=shutil.which("kustomize")
    if cmd: out=subprocess.check_output([cmd,"build","."],text=True)
    elif shutil.which("kubectl"): out=subprocess.check_output(["kubectl","kustomize","."],text=True)
    else: pytest.skip("neither kustomize nor kubectl is installed")
    yaml=pytest.importorskip("yaml")
    docs=[d for d in yaml.safe_load_all(out) if d]
    dashboard=next(d for d in docs if d["kind"]=="ConfigMap" and d["metadata"]["name"]=="tw-stock-demo-dashboard")
    assert dashboard["metadata"]["labels"]["grafana_dashboard"]=="1"
    assert dashboard["metadata"]["name"]=="tw-stock-demo-dashboard"
    assert dashboard["data"]["tw-stock-demo.json"].encode()==pathlib.Path("dashboards/tw-stock-demo.json").read_bytes()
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
    assert job["spec"]["backoffLimit"] == 1
    assert job["spec"]["activeDeadlineSeconds"] == 1800
    assert "argocd.argoproj.io/hook" not in cron["metadata"].get("annotations",{})
    assert job["metadata"]["annotations"]["argocd.argoproj.io/hook"]=="Sync"
    assert job["metadata"]["annotations"]["argocd.argoproj.io/hook-delete-policy"]=="BeforeHookCreation"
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
