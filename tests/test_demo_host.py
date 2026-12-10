import base64
import hashlib
import json
import os
import pwd
import stat
import pathlib
import re
import shutil
import subprocess

import pytest

yaml = pytest.importorskip("yaml")
ROOT = pathlib.Path(__file__).resolve().parents[1]
HOST = ROOT / "deploy/demo-host"


def docs(path):
    return [d for d in yaml.safe_load_all(path.read_text()) if d]


def build_overlay():
    if shutil.which("kustomize"):
        out = subprocess.check_output(["kustomize", "build", "--load-restrictor", "LoadRestrictionsNone", str(HOST / "app")], text=True)
    elif shutil.which("kubectl"):
        out = subprocess.check_output(["kubectl", "kustomize", "--load-restrictor", "LoadRestrictionsNone", str(HOST / "app")], text=True)
    else:
        pytest.skip("neither kustomize nor kubectl is installed")
    return [d for d in yaml.safe_load_all(out) if d]


def build_root():
    if shutil.which("kustomize"):
        out = subprocess.check_output(["kustomize", "build", "--load-restrictor", "LoadRestrictionsNone", str(ROOT)], text=True)
    elif shutil.which("kubectl"):
        out = subprocess.check_output(["kubectl", "kustomize", "--load-restrictor", "LoadRestrictionsNone", str(ROOT)], text=True)
    else:
        pytest.skip("neither kustomize nor kubectl is installed")
    return [d for d in yaml.safe_load_all(out) if d]


def by_name(items, kind, name):
    return next(d for d in items if d["kind"] == kind and d["metadata"]["name"] == name)


def test_app_overlay_keeps_pipeline():
    items = build_overlay()
    for kind, name in (("StatefulSet", "stock-demo-pg"), ("Service", "stock-demo-pg"), ("CronJob", "stock-demo-daily"), ("Job", "stock-demo-backfill"), ("ConfigMap", "tw-stock-taiex-dashboard")):
        assert by_name(items, kind, name)
    assert by_name(items, "Job", "stock-demo-backfill")["metadata"]["labels"]["demo-host/phase"] == "backfill"


def test_app_overlay_drops_unwanted():
    items = build_overlay()
    triples = {(d["kind"], d["metadata"]["name"]) for d in items}
    assert not any(k == "Namespace" for k, _ in triples)
    assert not any(n in {"stock-demo-live", "tw-stock-demo-dashboard-v2"} for _, n in triples)
    assert not any(k == "ServiceMonitor" for k, _ in triples)
    root_triples = {(d["kind"], d["metadata"]["name"]) for d in build_root()}
    for item in (("Namespace", "stock-demo"), ("Deployment", "stock-demo-live"), ("Service", "stock-demo-live"), ("ServiceMonitor", "stock-demo-live"), ("ConfigMap", "tw-stock-demo-dashboard-v2")):
        assert item in root_triples


def test_overlay_matches_root_inputs():
    root = yaml.safe_load((ROOT / "kustomization.yaml").read_text())
    overlay = yaml.safe_load((HOST / "app/kustomization.yaml").read_text())
    paths = {item.removeprefix("../../../") for item in overlay["resources"] if item not in {"grafana.yaml", "dashboard-provider.yaml", "pg-backup.yaml"}}
    assert paths == set(root["resources"]) - {"deploy/namespace.yaml"}
    strip = lambda files: {item.split("=", 1)[-1].removeprefix("../../../") for item in files}
    root_app = next(g for g in root["configMapGenerator"] if g["name"] == "stock-demo-app")
    overlay_app = next(g for g in overlay["configMapGenerator"] if g["name"] == "stock-demo-app")
    assert strip(overlay_app["files"]) == strip(root_app["files"])
    root_taiex = next(g for g in root["configMapGenerator"] if g["name"] == "tw-stock-taiex-dashboard")
    overlay_taiex = next(g for g in overlay["configMapGenerator"] if g["name"] == "tw-stock-taiex-dashboard")
    assert strip(overlay_taiex["files"]) == strip(root_taiex["files"])


def test_every_rendered_kind_is_deployable_by_deployer():
    items = build_overlay()
    groups = {"": {"ConfigMap", "Service", "PersistentVolumeClaim"}, "apps": {"Deployment", "StatefulSet"}, "batch": {"Job", "CronJob"}}
    for d in items:
        assert d["kind"] in groups.get(d["apiVersion"].split("/")[0] if "/" in d["apiVersion"] else "", set())
        assert d["metadata"].get("namespace") == "stock-demo"


def test_only_grafana_nodeport_and_no_host_exposure():
    items = build_overlay()
    exposed = {
        (service["metadata"]["name"], port.get("nodePort"))
        for service in items
        if service["kind"] == "Service"
        for port in service.get("spec", {}).get("ports", [])
        if port.get("nodePort") is not None
        or service.get("spec", {}).get("type") in {"NodePort", "LoadBalancer"}
    }
    assert exposed == {("grafana", 30300)}
    raw = "\n".join(p.read_text() for base in (HOST / "app", HOST / "platform") for p in base.rglob("*.yaml"))
    for forbidden in ("LoadBalancer", "externalIPs", "hostPort", "hostNetwork", "hostPath"):
        assert forbidden not in raw


def test_grafana_pinned_and_locked_down():
    d = by_name(build_overlay(), "Deployment", "grafana")
    spec = d["spec"]["template"]["spec"]
    c = spec["containers"][0]
    env = {e["name"]: e for e in c["env"]}
    assert "@sha256:" in c["image"] and env["GF_PLUGINS_PREINSTALL"]["value"].endswith("@7.3.0")
    assert env["GF_AUTH_ANONYMOUS_ENABLED"]["value"] == "false"
    assert env["GF_USERS_ALLOW_SIGN_UP"]["value"] == "false"
    assert env["GF_SECURITY_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "grafana-admin"
    assert d["spec"]["strategy"]["type"] == "Recreate"
    sc = c["securityContext"]
    assert sc == {"runAsNonRoot": True, "runAsUser": 472, "runAsGroup": 472, "readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}, "seccompProfile": {"type": "RuntimeDefault"}}


def test_grafana_provisioning():
    items = build_overlay()
    d = by_name(items, "Deployment", "grafana")
    mounts = {m["mountPath"]: m for m in d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]}
    dashboard_path = mounts["/var/lib/grafana-dashboards"]["mountPath"]
    cm = by_name(items, "ConfigMap", "grafana-dashboard-provider")
    provider = yaml.safe_load(cm["data"]["provider.yaml"])
    assert provider["providers"][0]["options"]["path"] == dashboard_path
    assert provider["providers"][0]["allowUiUpdates"] is False
    assert provider["providers"][0]["disableDeletion"] is True
    assert mounts["/etc/grafana/provisioning/datasources"]


def test_deployer_role():
    items = docs(HOST / "platform/deployer-rbac.yaml")
    role = by_name(items, "Role", "deployer")
    assert {tuple(r["resources"]): set(r["verbs"]) for r in role["rules"]} == {
        ("configmaps", "services", "persistentvolumeclaims"): {"get", "list", "watch", "create", "update", "patch", "delete"},
        ("deployments", "statefulsets"): {"get", "list", "watch", "create", "update", "patch", "delete"},
        ("jobs", "cronjobs"): {"get", "list", "watch", "create", "update", "patch", "delete"},
        ("pods",): {"get", "list", "watch"}, ("pods/log",): {"get"}}
    assert all(d["kind"] not in {"ClusterRole", "ClusterRoleBinding"} for d in items)
    binding = by_name(items, "RoleBinding", "deployer")
    assert binding["metadata"]["namespace"] == "stock-demo"
    assert not any("kgi-collector" in p.read_text() and "deployer" in p.read_text() for p in (HOST / "platform").glob("*.yaml"))


def test_namespaces_pod_security():
    ns = {d["metadata"]["name"]: d for d in docs(HOST / "platform/namespaces.yaml")}
    assert ns["stock-demo"]["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "baseline"
    assert ns["kgi-collector"]["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"


def test_kgi_collector_netpol():
    deny, dns = docs(HOST / "platform/kgi-collector-netpol.yaml")
    assert deny["spec"] == {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}
    rule = dns["spec"]["egress"][0]
    assert len(rule["to"]) == 1
    assert rule["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == "kube-system"
    assert rule["to"][0]["podSelector"]["matchLabels"]["k8s-app"] == "kube-dns"
    assert rule["ports"] == [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]


def test_k3s_config_and_version_pins():
    cfg = yaml.safe_load((HOST / "k3s-config.yaml").read_text())
    assert cfg == {"disable": ["traefik", "servicelb"], "flannel-backend": "host-gw", "secrets-encryption": True, "write-kubeconfig-mode": "0600", "kube-proxy-arg": ["nodeport-addresses=TS_IP/32"], "kube-apiserver-arg": ["enable-admission-plugins=NodeRestriction,DenyServiceExternalIPs"]}
    assert "After=tailscaled.service" in (HOST / "k3s-after-tailscale.conf").read_text()
    assert "Wants=tailscaled.service" in (HOST / "k3s-after-tailscale.conf").read_text()
    boot = (HOST / "bootstrap.sh").read_text()
    for pin in ("v1.37.3+k3s1", "08ff1663d3e1aa392785c3d8928a33b296ccb6753037e00b490ce35a9810ec3c", "77c474604bef328a4fd421fd5161c9ab3acedf32", "ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b"):
        assert pin in boot


def test_backup_cronjob_locked_down():
    items = docs(HOST / "app/pg-backup.yaml")
    cron = by_name(items, "CronJob", "stock-demo-pg-backup")
    job = cron["spec"]["jobTemplate"]["spec"]
    pod = job["template"]["spec"]
    container = pod["containers"][0]
    pg = by_name(docs(ROOT / "deploy/postgres.yaml"), "StatefulSet", "stock-demo-pg")["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == pg["image"]
    assert cron["spec"]["schedule"] == "0 20 * * *" and cron["spec"]["timeZone"] == "Etc/UTC"
    assert cron["spec"]["concurrencyPolicy"] == "Forbid" and cron["spec"]["successfulJobsHistoryLimit"] == cron["spec"]["failedJobsHistoryLimit"] == 3
    assert job["backoffLimit"] == 0 and job["activeDeadlineSeconds"] == 1800 and job["ttlSecondsAfterFinished"] == 604800
    assert cron["spec"]["jobTemplate"]["metadata"]["labels"]["app"] == "stock-demo-pg-backup"
    assert pod["securityContext"]["runAsUser"] == pod["securityContext"]["runAsGroup"] == pod["securityContext"]["fsGroup"] == 70
    assert pod["securityContext"]["runAsNonRoot"] is True and pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert pod["automountServiceAccountToken"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["runAsUser"] == 70 and container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert next(e for e in container["env"] if e["name"] == "PGPASSWORD")["valueFrom"]["secretKeyRef"]["key"] == "password"
    assert "requests" in container["resources"] and "limits" in container["resources"]
    assert not any("password" in item or "stock-demo-pg" in item for item in container.get("command", []) + container.get("args", []))
    assert "pg_dump" in container["args"][0] and "-Fc" in container["args"][0]


def test_backup_script_retention_partial_and_lock(tmp_path):
    cron=by_name(docs(HOST/"app/pg-backup.yaml"),"CronJob","stock-demo-pg-backup")
    script=cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["args"][0]
    bindir=tmp_path/"bin"; bindir.mkdir()
    write_stub(bindir/"flock", '[[ ${LOCK_FAIL:-0} == 0 ]]\n')
    write_stub(bindir/"pg_dump", 'out=; while (($#)); do if [[ $1 == -f ]]; then out=$2; shift 2; else shift; fi; done; printf dump > "$out"; [[ ${DUMP_FAIL:-0} == 0 ]]\n')
    backups=tmp_path/"backups"; backups.mkdir()
    script=script.replace("/backups",str(backups))
    seeded={f"stockdemo-20000101T00000{i}Z.dump" for i in range(1,10)}
    for name in seeded: (backups/name).write_text("old")
    stale=backups/"stale.partial-other"; stale.write_text("old"); os.utime(stale,(1,1))
    fresh=backups/"other.partial-host"; fresh.write_text("keep")
    env=os.environ.copy(); env.update({"PATH":f"{bindir}:{os.environ.get('PATH','/usr/bin:/bin')}","PGHOST":"pg","PGUSER":"u","PGDATABASE":"db"}); env.pop("HOSTNAME",None)
    result=subprocess.run(["/bin/sh","-c",script],env={**env,"BACKUP_DIR":str(backups)},text=True,capture_output=True)
    assert result.returncode==0,result.stderr
    assert not stale.exists() and fresh.exists()
    dumps=sorted(backups.glob("stockdemo-*Z.dump"))
    kept={p.name for p in dumps}
    new_dumps=kept-seeded
    assert len(kept)==7 and len(new_dumps)==1
    assert {f"stockdemo-20000101T00000{i}Z.dump" for i in range(1,3)}.isdisjoint(kept)
    assert {f"stockdemo-20000101T00000{i}Z.dump" for i in range(4,10)} <= kept
    assert (backups/next(iter(new_dumps))).is_file()
    assert "stockdemo-" in result.stdout
    failed=tmp_path/"failed"; failed.mkdir(); (failed/"stockdemo-20000101T000000Z.dump").write_text("good")
    other=failed/"stockdemo-20000102T000000Z.dump.partial-other"; other.write_text("other")
    result=subprocess.run(["/bin/sh","-c",script],env={**env,"BACKUP_DIR":str(failed),"DUMP_FAIL":"1"},text=True,capture_output=True)
    assert result.returncode!=0 and len(list(failed.glob("*.dump")))==1 and other.exists() and set(failed.glob("*.partial-*"))=={other}
    locked=tmp_path/"locked"; locked.mkdir()
    result=subprocess.run(["/bin/sh","-c",script],env={**env,"BACKUP_DIR":str(locked),"LOCK_FAIL":"1"},text=True,capture_output=True)
    assert result.returncode!=0 and "another backup is running" in result.stdout and not list(locked.glob("*.dump"))


def test_bootstrap_datastore_copy(tmp_path):
    def setup(case):
        case.mkdir(parents=True, exist_ok=True)
        env, bindir = shell_env(case)
        data = pathlib.Path(env["K3S_DATA_DIR"]) / "server"
        for item in ("db", "cred", "tls"):
            (data / item).mkdir(parents=True)
            (data / item / "sample").write_text("value")
        (data / "token").write_text("TOKEN-CANARY")
        write_stub(bindir / "k3s", 'printf "k3s version v1.37.3+k3s1\\n"\n')
        write_stub(bindir / "systemctl", 'printf "%s\\n" "$*" >> "$CALL_LOG"\n')
        write_stub(bindir / "cp", 'printf "cp\\n" >> "$CALL_LOG"; /bin/cp "$@"\n')
        write_stub(bindir / "curl", 'printf "curl\\n" >> "$CALL_LOG"\n')
        return env, bindir, data

    env, bindir, data = setup(tmp_path / "installed")
    for i in range(1, 4):
        (pathlib.Path(env["BACKUP_DIR"]) / f"k3s-2026120{i}T000000Z").mkdir(parents=True)
    env["K3S_BIN_DIR"] = str(tmp_path / "installed" / "bin")
    result = run_bootstrap(tmp_path, "umask 0022; install_k3s; printf 'UMASK=%s\\n' \"$(umask)\"", env)
    assert result.returncode == 0, result.stderr
    assert "UMASK=0022" in result.stdout and "TOKEN-CANARY" not in result.stdout + result.stderr
    calls = pathlib.Path(env["CALL_LOG"]).read_text().splitlines()
    assert calls == ["stop k3s", "cp", "start k3s"]
    backups = sorted(pathlib.Path(env["BACKUP_DIR"]).glob("k3s-*Z"))
    assert len(backups) == 3 and not list(pathlib.Path(env["BACKUP_DIR"]).glob("*.partial"))
    saved = backups[-1] / "token"
    assert all((backups[-1]/item).exists() for item in ("db","cred","tls","token"))
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert stat.S_IMODE(backups[-1].stat().st_mode)==0o700 and stat.S_IMODE(pathlib.Path(env["BACKUP_DIR"]).stat().st_mode)==0o700
    assert all(stat.S_IMODE(p.stat().st_mode) & 0o077 == 0 for p in backups[-1].rglob("*"))

    mismatch=tmp_path/"mismatch"; env,bindir,_=setup(mismatch)
    write_stub(bindir/"k3s", 'printf "k3s version v0.1.0\\n"\n')
    result=run_bootstrap(mismatch,"install_k3s",env)
    assert result.returncode!=0 and not pathlib.Path(env["CALL_LOG"]).exists()

    fresh=tmp_path/"fresh"; fresh.mkdir(); env,bindir=shell_env(fresh)
    write_stub(bindir/"k3s", 'printf "k3s version v1.37.3+k3s1\\n"\n')
    write_stub(bindir/"systemctl", 'printf "%s\\n" "$*" >> "$CALL_LOG"\n')
    result=run_bootstrap(fresh,"install_k3s",env)
    assert result.returncode==0 and not pathlib.Path(env["CALL_LOG"]).exists()

    for missing in ("token","cred","tls"):
        case=tmp_path/f"missing-{missing}"; env,bindir,data=setup(case)
        target=data/missing
        if target.is_dir(): shutil.rmtree(target)
        else: target.unlink()
        result=run_bootstrap(case,"install_k3s",env)
        assert result.returncode!=0 and not pathlib.Path(env["CALL_LOG"]).exists()

    failed=tmp_path/"copy-failure"; env,bindir,_=setup(failed)
    clean=failed/"temp-marker"; clean.mkdir(); env["CLEAN_DIR"]=str(clean)
    write_stub(bindir/"cp",'printf "cp\\n" >> "$CALL_LOG"; exit 7\n')
    result=run_bootstrap(failed,'TEMP_DIRS+=("$CLEAN_DIR"); install_k3s',env)
    assert result.returncode!=0 and not clean.exists()
    calls=pathlib.Path(env["CALL_LOG"]).read_text().splitlines()
    assert calls==["stop k3s","cp","start k3s"] and not list(pathlib.Path(env["BACKUP_DIR"]).glob("*.partial"))

    restart=tmp_path/"restart-failure"; env,bindir,_=setup(restart)
    write_stub(bindir/"systemctl", 'printf "%s\\n" "$*" >> "$CALL_LOG"; [[ $1 != start ]] || exit 9\n')
    clean=restart/"temp-marker"; clean.mkdir(); env["CLEAN_DIR"]=str(clean)
    result=run_bootstrap(restart,'TEMP_DIRS+=("$CLEAN_DIR"); install_k3s',env)
    assert result.returncode!=0 and not clean.exists()
    assert pathlib.Path(env["CALL_LOG"]).read_text().splitlines()==["stop k3s","cp","start k3s","start k3s"]
    assert "TOKEN-CANARY" not in result.stdout+result.stderr


def write_stub(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + content)
    path.chmod(0o755)


def write_python_stub(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env python3\n" + content)
    path.chmod(0o755)


def shell_env(tmp_path, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    capture = tmp_path / "stdin"
    capture.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "BOOTSTRAP": str(HOST / "bootstrap.sh"), "CALL_LOG": str(tmp_path / "calls"), "CAPTURE_DIR": str(capture), "TMPDIR": str(tmp_path), "HOME": str(tmp_path), "K3S_DATA_DIR": str(tmp_path / "k3s-data"), "BACKUP_DIR": str(tmp_path / "backups")})
    assert pathlib.Path(env["K3S_DATA_DIR"]) == tmp_path / "k3s-data"
    assert pathlib.Path(env["BACKUP_DIR"]) == tmp_path / "backups"
    env.update({k: str(v) for k, v in extra.items()})
    return env, bindir


def run_bootstrap(tmp_path, command, env, input_text=None):
    return subprocess.run(["/bin/bash", "-c", 'source "$BOOTSTRAP"; ' + command], cwd=ROOT, env=env, input=input_text, text=True, capture_output=True)


def deploy_harness(tmp_path, record=None, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    state = tmp_path / "record.json"
    if record is not None:
        state.write_text(json.dumps(record))
    env = os.environ.copy()
    env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "CALL_LOG": str(tmp_path / "kubectl.jsonl"), "GIT_LOG": str(tmp_path / "git.jsonl"), "STATE_FILE": str(state), "TEST_ROOT": str(ROOT), "HEAD_SHA": "b" * 40, "CURRENT_SHA": "a" * 40, "PREVIOUS_SHA": "c" * 40, "GET_RECORD_ERROR": "", "DIRTY_TREE": "0", "FAIL_BACKFILL": "0", "FAIL_ROLLOUT": "0", "FAIL_KUSTOMIZE": "0", "FAIL_WORKTREE": "0", "JOB_CONDITIONS": "True|", "COMPLETE_STATUS": "True", "JOBS_RESULT": "", "JOB_ACTIVE_RESULT": "", "ALL_JOBS_RESULT": "", "SUSPENDED_CJ": ""})
    env.update({k: str(v) for k, v in extra.items()})
    write_python_stub(bindir / "git", r'''
import json, os, pathlib, shutil, sys
a=sys.argv[1:]; pathlib.Path(os.environ["GIT_LOG"]).open("a").write(json.dumps(a)+"\n")
if "rev-parse" in a and "--show-toplevel" in a: print(os.environ["TEST_ROOT"]); raise SystemExit
if "status" in a: print(" M dirty" if os.environ.get("DIRTY_TREE")=="1" else "", end=""); raise SystemExit
if "rev-parse" in a and "HEAD" in a: print(os.environ["HEAD_SHA"]); raise SystemExit
if "cat-file" in a: raise SystemExit(1 if os.environ.get("UNKNOWN_COMMIT")=="1" else 0)
if "worktree" in a and "add" in a:
    if os.environ.get("FAIL_WORKTREE")=="1": raise SystemExit(1)
    target=pathlib.Path(a[a.index("--")+1]); (target/"deploy/demo-host/app").mkdir(parents=True)
    (target/"deploy/demo-host/app/kustomization.yaml").write_text("kind: Kustomization\n")
if "worktree" in a and "remove" in a:
    target=pathlib.Path(a[a.index("--")+1]); shutil.rmtree(target, ignore_errors=True)
''')
    write_python_stub(bindir / "kubectl", r'''
import json, os, pathlib, re, sys, yaml
a=sys.argv[1:]; pathlib.Path(os.environ["CALL_LOG"]).open("a").write(json.dumps(a)+"\n")
def has(x): return x in a
if "kustomize" in a:
    if os.environ.get("FAIL_KUSTOMIZE")=="1": raise SystemExit(1)
    print("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: fake}\n"); raise SystemExit
if has("get") and "configmap" in a:
    if os.environ.get("GET_RECORD_ERROR"): print(os.environ["GET_RECORD_ERROR"],file=sys.stderr); raise SystemExit(1)
    p=pathlib.Path(os.environ["STATE_FILE"])
    if not p.exists(): print("Error from server (NotFound): missing",file=sys.stderr); raise SystemExit(1)
    d=json.loads(p.read_text())
    if "name" in a: print("configmap/demo-host-deploys"); raise SystemExit
    m=re.search(r"\.data\.(current|previous|attempt|history)", " ".join(a))
    if m: print(d.get(m.group(1),""),end=""); raise SystemExit
if has("get") and "cronjob" in a:
    name=a[a.index("cronjob")+1]
    print("true" if name in os.environ.get("SUSPENDED_CJ","").split(",") else "false"); raise SystemExit
if has("get") and "jobs" in a:
    if "-l" not in a: print(os.environ.get("ALL_JOBS_RESULT",""),end="")
    elif "completionTime" in " ".join(a): print(os.environ.get("JOBS_RESULT",""),end="")
    elif "status.conditions" in " ".join(a): print(os.environ.get("JOB_ACTIVE_RESULT",""),end="")
    else: print(os.environ.get("JOBS_RESULT",""),end="")
    raise SystemExit
if has("get") and "job" in a:
    out=" ".join(a)
    if "Complete" in out and "Failed" in out: print(os.environ.get("JOB_CONDITIONS","True|"),end="")
    elif "Complete" in out: print(os.environ.get("COMPLETE_STATUS","True"),end="")
    raise SystemExit
if has("create") and "configmap" in a:
    data={}
    for arg in a:
        if arg.startswith("--from-literal="):
            k,v=arg[len("--from-literal="):].split("=",1); data[k]=v
    print(yaml.safe_dump({"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"demo-host-deploys","namespace":"stock-demo"},"data":data}),end=""); raise SystemExit
if has("label") and "--local" in a:
    print(sys.stdin.read(),end=""); raise SystemExit
if has("apply") and "-f" in a:
    ix=a.index("-f"); obj=yaml.safe_load(sys.stdin.read() if a[ix+1]=="-" else pathlib.Path(a[ix+1]).read_text())
    if obj and obj.get("kind")=="ConfigMap" and obj.get("metadata",{}).get("name")=="demo-host-deploys": pathlib.Path(os.environ["STATE_FILE"]).write_text(json.dumps(obj.get("data",{})))
    if obj and obj.get("kind")=="Job": pathlib.Path(os.environ["JOB_MANIFEST"]).write_text(yaml.safe_dump(obj)) if os.environ.get("JOB_MANIFEST") else None
    raise SystemExit
if has("wait") and "job/stock-demo-backfill" in " ".join(a) and os.environ.get("FAIL_BACKFILL")=="1": raise SystemExit(1)
if has("rollout") and "status" in a and os.environ.get("FAIL_ROLLOUT")=="1": raise SystemExit(1)
if has("patch") and "deployment" in a and '"replicas":1' in "".join(a) and os.environ.get("FAIL_GRAFANA_RECOVERY")=="1": raise SystemExit(1)
if has("logs"): print("JOB-LOG")
''')
    write_stub(bindir / "sleep", 'exit 0\n')
    return env, bindir


def run_deploy(tmp_path, env, *args):
    return subprocess.run(["/bin/bash", str(HOST / "deploy.sh"), *args], cwd=ROOT, env=env, text=True, capture_output=True)


def calls_from(env):
    p=pathlib.Path(env["CALL_LOG"])
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def record_from(env):
    p=pathlib.Path(env["STATE_FILE"])
    return json.loads(p.read_text()) if p.exists() else None


def test_deploy_refuses_dirty_tree(tmp_path):
    env, _ = deploy_harness(tmp_path, DIRTY_TREE="1")
    result = run_deploy(tmp_path, env, "deploy")
    assert result.returncode == 1 and "FAIL: working tree is not clean" in result.stderr
    assert not any("apply" in " ".join(c) for c in calls_from(env)) and record_from(env) is None
    env["DIRTY_TREE"] = "0"
    result = run_deploy(tmp_path, env, "deploy")
    assert result.returncode == 0, result.stderr
    assert any("apply" in " ".join(c) for c in calls_from(env))


def test_deploy_record_success_and_failure(tmp_path):
    prior={"current":"a"*40,"previous":"c"*40,"attempt":"","history":""}
    env, _=deploy_harness(tmp_path, prior)
    result=run_deploy(tmp_path,env,"deploy")
    assert result.returncode==0,result.stderr
    stored=record_from(env)
    assert (stored["previous"],stored["current"],stored["attempt"])==("a"*40,"b"*40,"")
    calls=calls_from(env)
    assert any("rollout restart deployment/grafana" in " ".join(c) for c in calls)
    assert all(c[:2]==["-n","stock-demo"] for c in calls)
    assert calls.index(next(c for c in calls if "wait" in c and "stock-demo-backfill" in " ".join(c))) < max(i for i,c in enumerate(calls) if "apply" in c and "-f" in c)
    faildir=tmp_path/"failed"; faildir.mkdir()
    env,_=deploy_harness(faildir,prior,FAIL_BACKFILL="1")
    result=run_deploy(faildir,env,"deploy")
    assert result.returncode!=0
    stored=record_from(env)
    assert stored["current"]==prior["current"] and stored["previous"]==prior["previous"] and stored["attempt"]=="b"*40


def test_redeploy_same_sha_keeps_previous(tmp_path):
    prior={"current":"b"*40,"previous":"c"*40,"attempt":"b"*40,"history":"older"}
    env,_=deploy_harness(tmp_path,prior)
    result=run_deploy(tmp_path,env,"deploy")
    assert result.returncode==0,result.stderr
    stored=record_from(env)
    assert stored["current"]=="b"*40 and stored["previous"]=="c"*40 and stored["attempt"]==""
    assert stored["history"].splitlines()[0].endswith(" " + "b"*40 + " deploy")


def test_history_capped_at_20(tmp_path):
    history="\n".join(f"2026-12-{i:02d}T00:00:00Z {'d'*40} deploy" for i in range(25,0,-1))
    env,_=deploy_harness(tmp_path,{"current":"b"*40,"previous":"c"*40,"attempt":"","history":history})
    result=run_deploy(tmp_path,env,"deploy")
    assert result.returncode==0,result.stderr
    lines=record_from(env)["history"].splitlines()
    assert len(lines)==20 and lines[0].endswith(" " + "b"*40 + " deploy") and lines[-1]=="2026-12-07T00:00:00Z " + "d"*40 + " deploy"


def test_record_read_error_aborts(tmp_path):
    env,_=deploy_harness(tmp_path,GET_RECORD_ERROR="Error: forbidden")
    result=run_deploy(tmp_path,env,"deploy")
    assert result.returncode!=0 and record_from(env) is None
    env["GET_RECORD_ERROR"]=""
    result=run_deploy(tmp_path,env,"deploy")
    assert result.returncode==0,result.stderr
    assert record_from(env)["current"]=="b"*40


def test_rollback_uses_previous_and_skips_backfill(tmp_path):
    prior={"current":"b"*40,"previous":"a"*40,"attempt":"","history":""}
    env,_=deploy_harness(tmp_path,prior)
    result=run_deploy(tmp_path,env,"rollback")
    assert result.returncode==0,result.stderr
    calls=calls_from(env); gitcalls=[json.loads(x) for x in pathlib.Path(env["GIT_LOG"]).read_text().splitlines()]
    rendered=next(i for i,c in enumerate(calls) if "kustomize" in c)
    deleted=next(i for i,c in enumerate(calls) if "delete" in c and "stock-demo-backfill" in c)
    assert rendered<deleted and any("a"*40 in " ".join(c) for c in gitcalls if "add" in c)
    assert not any("phase=backfill" in " ".join(c) for c in calls)
    assert any("rollout restart deployment/grafana" in " ".join(c) for c in calls)
    assert record_from(env)["current"]=="a"*40 and record_from(env)["previous"]=="b"*40
    assert any("remove" in c for c in gitcalls)


def test_rollback_after_failed_deploy_targets_current(tmp_path):
    prior={"current":"a"*40,"previous":"c"*40,"attempt":"b"*40,"history":""}
    env,_=deploy_harness(tmp_path,prior)
    result=run_deploy(tmp_path,env,"rollback")
    assert result.returncode==0,result.stderr
    gitcalls=[json.loads(x) for x in pathlib.Path(env["GIT_LOG"]).read_text().splitlines()]
    assert any("a"*40 in " ".join(c) for c in gitcalls if "add" in c)
    stored=record_from(env)
    assert stored["current"]==prior["current"] and stored["previous"]==prior["previous"] and stored["attempt"]==""


def test_rollback_refusals_and_failure(tmp_path):
    for idx,prior,unknown in (("empty",{"current":"a"*40,"previous":"","attempt":"","history":""},"0"),("hex",{"current":"a"*40,"previous":"xyz","attempt":"","history":""},"0"),("unknown",{"current":"a"*40,"previous":"d"*40,"attempt":"","history":""},"1")):
        case=tmp_path/idx; case.mkdir(); env,_=deploy_harness(case,prior,UNKNOWN_COMMIT=unknown)
        result=run_deploy(case,env,"rollback")
        assert result.returncode==1 and not any("apply" in " ".join(c) for c in calls_from(env))
    case=tmp_path/"rollout"; case.mkdir(); prior={"current":"b"*40,"previous":"a"*40,"attempt":"","history":""}
    env,_=deploy_harness(case,prior,FAIL_ROLLOUT="1")
    result=run_deploy(case,env,"rollback")
    assert result.returncode!=0 and record_from(env)==prior
    case=tmp_path/"add-fail"; case.mkdir(); env,_=deploy_harness(case,prior,FAIL_WORKTREE="1")
    result=run_deploy(case,env,"rollback")
    assert result.returncode!=0
    gitcalls=[json.loads(x) for x in pathlib.Path(env["GIT_LOG"]).read_text().splitlines()]
    assert any("remove" in c for c in gitcalls)
    worktree_add=next(c for c in gitcalls if "worktree" in c and "add" in c)
    assert not pathlib.Path(worktree_add[worktree_add.index("--")+1]).exists()
    case=tmp_path/"render-fail"; case.mkdir(); env,_=deploy_harness(case,prior,FAIL_KUSTOMIZE="1")
    result=run_deploy(case,env,"rollback")
    assert result.returncode!=0 and not any("delete" in " ".join(c) for c in calls_from(env))


def test_unknown_verb_and_status(tmp_path):
    env,_=deploy_harness(tmp_path,{"current":"a"*40,"previous":"b"*40,"attempt":"","history":"entry"})
    result=run_deploy(tmp_path,env,"nonsense")
    assert result.returncode==2
    result=run_deploy(tmp_path,env,"status")
    assert result.returncode==0 and all(x in result.stdout for x in ("current: "+"a"*40,"previous: "+"b"*40,"attempt:","entry"))
    assert not any("apply" in " ".join(c) for c in calls_from(env))


def test_backup_now_and_backups(tmp_path):
    env,_=deploy_harness(tmp_path,JOB_ACTIVE_RESULT="running stock-demo-pg-backup  \n")
    result=run_deploy(tmp_path,env,"backup-now")
    assert result.returncode==1 and not any("create job" in " ".join(c) for c in calls_from(env))
    case=tmp_path/"failed"; case.mkdir(); env,_=deploy_harness(case,JOB_ACTIVE_RESULT="old False True\n",JOB_CONDITIONS="False|True",COMPLETE_STATUS="False")
    result=run_deploy(case,env,"backup-now")
    assert result.returncode!=0 and "JOB-LOG" in result.stdout
    calls=calls_from(env); create=next(" ".join(c) for c in calls if "create" in c)
    assert re.search(r"stock-demo-pg-backup-manual-[0-9]{14}",create)
    assert any("wait" not in " ".join(c) and "get" in c for c in calls)
    case=tmp_path/"success"; case.mkdir()
    manual="stock-demo-pg-backup-manual-20261209120000"
    env,_=deploy_harness(case,JOBS_RESULT=f"{manual}\nstock-demo-pg-backup-manual-20261209110000\nstock-demo-pg-backup-manual-20261209100000\nstock-demo-pg-backup-manual-20261209090000\nscheduled-job\n")
    result=run_deploy(case,env,"backup-now")
    assert result.returncode==0,result.stderr
    deleted=[" ".join(c) for c in calls_from(env) if "delete" in c]
    assert any("20261209090000" in c for c in deleted) and all("scheduled-job" not in c for c in deleted)
    case=tmp_path/"backups"; case.mkdir()
    env,_=deploy_harness(case,JOBS_RESULT="True 2026-12-09T20:00:00Z newest-job\nTrue 2026-12-08T20:00:00Z older-job\n")
    result=run_deploy(case,env,"backups")
    assert result.returncode==0 and any("logs job/newest-job" in " ".join(c) for c in calls_from(env))
    case=tmp_path/"none"; case.mkdir(); env,_=deploy_harness(case,JOBS_RESULT="")
    result=run_deploy(case,env,"backups")
    assert result.returncode==1 and "no successful backup yet" in result.stderr


def test_restore_validation(tmp_path):
    env,_=deploy_harness(tmp_path)
    for args in (("../x",),("/backups/a.dump",),("stockdemo-1.dump",),("stockdemo-20261209T120000Z.dump","--to","postgres"),("stockdemo-20261209T120000Z.dump","--to","x;y")):
        result=run_deploy(tmp_path,env,"restore",*args)
        assert result.returncode==2
    assert not any("apply" in " ".join(c) for c in calls_from(env))


def test_record_configmap_not_in_overlay():
    assert shutil.which("kustomize") or shutil.which("kubectl")
    assert not any(d["kind"]=="ConfigMap" and d["metadata"]["name"]=="demo-host-deploys" for d in build_overlay())


def stub_restore_tools(bindir):
    write_stub(bindir/"pg_restore", 'printf "pg_restore %s\\n" "$*" >> "$DB_LOG"; [[ ${PGRESTORE_FAIL:-0} == 0 ]]\n')
    write_stub(bindir/"createdb", 'printf "createdb %s\\n" "$*" >> "$DB_LOG"\n')
    write_stub(bindir/"dropdb", 'printf "dropdb %s\\n" "$*" >> "$DB_LOG"\n')
    write_python_stub(bindir/"psql", r'''import os,sys,pathlib,re
a=sys.argv[1:]; ci=next((i for i,x in enumerate(a) if x in ("-c","-Atc") or x.endswith("c")),None); sql=a[ci+1] if ci is not None and ci+1<len(a) else ""; db=a[a.index("-d")+1] if "-d" in a else ""
pathlib.Path(os.environ["DB_LOG"]).open("a").write("psql "+db+" "+sql+"\n")
if "FROM pg_database" in sql: print("0")
elif "FROM pg_tables" in sql:
    tables=os.environ.get("LIVE_TABLES","a\nb") if db=="stockdemo" else os.environ.get("RESTORED_TABLES","a\nb")
    print(tables,end="" if not tables else "\n")
elif "SELECT format(" in sql:
    m=re.search(r"', '([^']*)'\)",sql); print("SELECT count(*) FROM public."+(m.group(1) if m else "unknown"))
elif "SELECT count(*) FROM public." in sql:
    table=sql.rsplit(".",1)[-1]
    print("4" if db!="stockdemo" and os.environ.get("COUNT_MISMATCH")=="1" else "3")
''')


def capture_restore_job(tmp_path, target="stockdemo_restore_check", **extra):
    env,_=deploy_harness(tmp_path,**extra)
    env["JOB_MANIFEST"]=str(tmp_path/"restore-job.yaml")
    if target=="stockdemo": env["DEMO_HOST_CONFIRM_RESTORE"]="stockdemo"
    args=["restore","stockdemo-20261209T120000Z.dump"]
    if target is not None: args.extend(("--to",target))
    result=run_deploy(tmp_path,env,*args)
    assert result.returncode==0,result.stderr+result.stdout
    manifest=yaml.safe_load(pathlib.Path(env["JOB_MANIFEST"]).read_text())
    return env,manifest


def test_restore_drill_never_writes_live_db(tmp_path):
    env,manifest=capture_restore_job(tmp_path,target=None)
    default_vars={e["name"]:e for e in manifest["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert default_vars["TARGET_DB"]["value"]=="stockdemo_restore_check"
    assert not any("patch cronjob" in " ".join(c) or "patch deployment grafana" in " ".join(c) for c in calls_from(env))
    pod=manifest["spec"]["template"]["spec"]; container=pod["containers"][0]
    assert container["image"].endswith("@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73")
    assert manifest["spec"]["activeDeadlineSeconds"]==840 and manifest["spec"]["activeDeadlineSeconds"]<900
    assert pod["automountServiceAccountToken"] is False and pod["securityContext"]["runAsUser"]==70
    assert container["securityContext"]["readOnlyRootFilesystem"] is True and container["securityContext"]["seccompProfile"]["type"]=="RuntimeDefault"
    assert container["securityContext"]["capabilities"]["drop"]==["ALL"]
    envvars={e["name"]:e for e in container["env"]}
    assert envvars["DUMP_FILE"]["value"]=="stockdemo-20261209T120000Z.dump" and envvars["TARGET_DB"]["value"]=="stockdemo_restore_check"
    assert envvars["PGHOST"]["value"]=="stock-demo-pg" and envvars["PGUSER"]["value"]=="stockdemo"
    assert envvars["PGPASSWORD"]["valueFrom"]["secretKeyRef"]=={"name":"stock-demo-pg","key":"password"}
    assert container["volumeMounts"][0]["readOnly"] is True
    script=container["args"][0]
    assert "--maintenance-db=stockdemo" in script and "format('SELECT count(*) FROM public.%I'" in script and "--no-privileges" in script
    assert "stockdemo_restore_check" in script and 'if [ "$TARGET_DB" = stockdemo ]; then' in script
    active=tmp_path/"active"; active.mkdir(); active_env,_=deploy_harness(active,ALL_JOBS_RESULT="restore-running stock-demo-pg-restore owner  \n")
    result=run_deploy(active,active_env,"restore","stockdemo-20261209T120000Z.dump")
    assert result.returncode==1 and not any("apply" in " ".join(c) for c in calls_from(active_env))
    terminal=tmp_path/"terminal"; terminal.mkdir(); terminal_env,terminal_manifest=capture_restore_job(terminal,ALL_JOBS_RESULT="restore-done stock-demo-pg-restore owner True \n")
    assert terminal_manifest["metadata"]["name"].startswith("stock-demo-pg-restore-")
    bindir=terminal/"db-bin"; bindir.mkdir(); stub_restore_tools(bindir)
    db_log=terminal/"db.log"; script_env={**os.environ,"PATH":f"{bindir}:{os.environ.get('PATH','/usr/bin:/bin')}","DB_LOG":str(db_log),"PGHOST":"stock-demo-pg","PGUSER":"stockdemo","PGPASSWORD":"secret","DUMP_FILE":"stockdemo-20261209T120000Z.dump","TARGET_DB":"stockdemo_restore_check"}
    result=subprocess.run(["/bin/sh","-c",script],env=script_env,text=True,capture_output=True)
    assert result.returncode==0,result.stderr+result.stdout
    dbcalls=db_log.read_text().splitlines()
    assert any(x.startswith("pg_restore --no-owner --no-privileges -d stockdemo_restore_check") for x in dbcalls)
    assert not any("pg_restore" in x and " -d stockdemo " in x for x in dbcalls)
    assert "scratch database removed" in result.stdout and "MATCH a 3" in result.stdout
    assert any("createdb --maintenance-db=stockdemo" in x for x in dbcalls) and any("dropdb --if-exists --maintenance-db=stockdemo" in x for x in dbcalls)
    for label,extra_env,expected in (("mismatch",{"COUNT_MISMATCH":"1"},"MISMATCH"),("missing",{"RESTORED_TABLES":"a"},"MISSING"),("empty",{"RESTORED_TABLES":""},"no restored tables")):
        case=terminal/label; case.mkdir(); log=case/"db.log"
        result=subprocess.run(["/bin/sh","-c",script],env={**script_env,"DB_LOG":str(log),**extra_env},text=True,capture_output=True)
        assert result.returncode!=0 and expected in result.stdout and "scratch database removed" in result.stdout


def test_real_restore_guarded_and_recovers(tmp_path):
    case=tmp_path/"unconfirmed"; case.mkdir(); env,_=deploy_harness(case)
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode==1 and not any("patch" in " ".join(c) for c in calls_from(env))
    case=tmp_path/"active-daily"; case.mkdir()
    env,_=deploy_harness(case,ALL_JOBS_RESULT="daily-job stock-demo-daily stock-demo-daily  \n",DEMO_HOST_CONFIRM_RESTORE="stockdemo")
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode==1
    calls=[" ".join(c) for c in calls_from(env)]
    suspend_daily=calls.index(next(c for c in calls if "patch cronjob stock-demo-daily" in c and '"suspend":true' in c))
    suspend_backup=calls.index(next(c for c in calls if "patch cronjob stock-demo-pg-backup" in c and '"suspend":true' in c))
    job_checks=[i for i,c in enumerate(calls) if "get jobs" in c]
    resume_index=next(i for i,c in enumerate(calls) if '"suspend":false' in c)
    assert max(suspend_daily,suspend_backup)<job_checks[-1]<resume_index
    assert any('"suspend":false' in c for c in calls)
    case=tmp_path/"success"; case.mkdir()
    env,manifest=capture_restore_job(case,"stockdemo",DEMO_HOST_CONFIRM_RESTORE="stockdemo")
    calls=[" ".join(c) for c in calls_from(env)]
    assert any("patch deployment grafana --type=merge -p {\"spec\":{\"replicas\":0}}" in c for c in calls)
    assert any("patch deployment grafana --type=merge -p {\"spec\":{\"replicas\":1}}" in c for c in calls)
    assert not any("scale" in c for c in calls)
    assert calls.index(next(c for c in calls if '"replicas":0' in c)) < next(i for i,c in enumerate(calls) if "wait --for=delete pod" in c)
    live_script=manifest["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert "--single-transaction --exit-on-error --clean --if-exists --no-owner -d stockdemo" in live_script
    assert manifest["spec"]["activeDeadlineSeconds"]<900
    case=tmp_path/"already-suspended"; case.mkdir()
    env,_=deploy_harness(case,ALL_JOBS_RESULT="restore-active stock-demo-pg-restore owner  \n",SUSPENDED_CJ="stock-demo-daily,stock-demo-pg-backup",DEMO_HOST_CONFIRM_RESTORE="stockdemo")
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode==1 and not any('"suspend":false' in " ".join(c) for c in calls_from(env))
    case=tmp_path/"grafana-recovery-fails"; case.mkdir()
    env,_=deploy_harness(case,DEMO_HOST_CONFIRM_RESTORE="stockdemo",FAIL_GRAFANA_RECOVERY="1")
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode==0,result.stderr
    calls=[" ".join(c) for c in calls_from(env)]
    assert any('"replicas":1' in c for c in calls)
    assert sum('"suspend":false' in c for c in calls)==2
    case=tmp_path/"job-failed"; case.mkdir()
    env,_=deploy_harness(case,DEMO_HOST_CONFIRM_RESTORE="stockdemo",JOB_CONDITIONS="False|True",COMPLETE_STATUS="False")
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode!=0 and "JOB-LOG" in result.stdout
    calls=[" ".join(c) for c in calls_from(env)]
    assert any('"replicas":1' in c for c in calls) and sum('"suspend":false' in c for c in calls)==2
    case=tmp_path/"timeout"; case.mkdir(); env,_=deploy_harness(case,DEMO_HOST_CONFIRM_RESTORE="stockdemo",JOB_CONDITIONS="|",COMPLETE_STATUS="False")
    result=run_deploy(case,env,"restore","stockdemo-20261209T120000Z.dump","--to","stockdemo")
    assert result.returncode!=0 and "JOB-LOG" in result.stdout
    calls=[" ".join(c) for c in calls_from(env)]
    assert next(i for i,c in enumerate(calls) if "logs job/stock-demo-pg-restore" in c)<next(i for i,c in enumerate(calls) if "delete job stock-demo-pg-restore" in c)
    assert any('"replicas":1' in c for c in calls) and sum('"suspend":false' in c for c in calls)==2


def stub_kubectl(bindir):
    write_stub(bindir / "kubectl", r'''
printf '%s\n' "$*" >> "$CALL_LOG"
case " $* " in
  *"create secret generic stock-demo-pg"*)
    case " $* " in *"--from-file=password="*) cat > "$CAPTURE_DIR/pg.password" ;; *) cat > "$CAPTURE_DIR/pg.grafana_password" ;; esac
    printf 'apiVersion: v1\nkind: Secret\nmetadata: {name: stub}\ndata: {}\n'
    ;;
  *"create secret generic tw-stock-demo-grafana-datasource"*) cat > "$CAPTURE_DIR/datasource.stdin"; printf 'apiVersion: v1\nkind: Secret\nmetadata: {name: stub}\ndata: {}\n' ;;
  *"create secret generic grafana-admin"*) cat > "$CAPTURE_DIR/admin.stdin"; printf 'apiVersion: v1\nkind: Secret\nmetadata: {name: stub}\ndata: {}\n' ;;
  *" apply -f - "*) cat > "$CAPTURE_DIR/apply.$RANDOM" ;;
  *"jsonpath={.data.password}"*) [[ ${EXIST_PG:-0} == 1 ]] || exit 1; printf '%s' "$PG_B64"; exit 0 ;;
  *"jsonpath={.data.grafana_password}"*) [[ ${EXIST_PG:-0} == 1 ]] || exit 1; printf '%s' "$GRAFANA_B64"; exit 0 ;;
  *"create token deployer"*) printf '%s' "$TOKEN_CANARY" ;;
  *"certificate-authority-data"*) printf CA-CONTENT ;;
  *"get secret stock-demo-pg"*) [[ ${EXIST_PG:-0} == 1 ]] && exit 0 || exit 1 ;;
  *"get secret grafana-admin"*) exit 1 ;;
esac
exit 0
''')


def test_bootstrap_refuses_hash_mismatch(tmp_path):
    env, bindir = shell_env(tmp_path)
    for name, binary, installer in (("binary", b"binary-wrong", b"installer-ok"), ("installer", b"binary-ok", b"installer-wrong")):
        case = tmp_path / name; case.mkdir()
        (case / "binary").write_bytes(binary); (case / "installer").write_bytes(installer)
        write_stub(bindir / "curl", 'out=$2; case "$3" in */install.sh) cp "$INSTALL_FILE" "$out" ;; *) cp "$BINARY_FILE" "$out" ;; esac\n')
        write_stub(bindir / "k3s", 'exit 1\n')
        write_stub(bindir / "install", r'''
if [[ $1 == -d ]]; then for target do :; done; mkdir -p "$target"; exit; fi
shift; shift; cp "$1" "$2"; chmod 755 "$2"
''')
        write_stub(bindir / "sh", 'printf "%s\\n" "$*" >> "$SH_LOG"\n')
        write_stub(bindir / "systemctl", 'exit 0\n')
        env.update({"BINARY_FILE": str(case / "binary"), "INSTALL_FILE": str(case / "installer"), "SH_LOG": str(case / "sh.log"), "K3S_BIN_DIR": str(case / "bin"), "ETC_DIR": str(case / "etc"), "SYSTEMD_DIR": str(case / "systemd"), "TS_IP": "100.100.1.2"})
        pathlib.Path(env["K3S_BIN_DIR"]).mkdir()
        assert pathlib.Path(env["K3S_BIN_DIR"]).parent == case
        env["TEST_K3S_SHA"] = hashlib.sha256(binary).hexdigest() if name == "installer" else "0" * 64
        env["TEST_INSTALL_SHA"] = hashlib.sha256(installer).hexdigest() if name == "binary" else "0" * 64
        result = run_bootstrap(tmp_path, "K3S_SHA256=$TEST_K3S_SHA K3S_INSTALL_SHA256=$TEST_INSTALL_SHA install_k3s", env)
        assert result.returncode != 0
        assert not (pathlib.Path(env["K3S_BIN_DIR"]) / "k3s").exists()
        assert not pathlib.Path(env["SH_LOG"]).exists()
    binary, installer = b"binary-good", b"installer-good"
    (tmp_path / "good-binary").write_bytes(binary); (tmp_path / "good-installer").write_bytes(installer)
    env.update({"BINARY_FILE": str(tmp_path / "good-binary"), "INSTALL_FILE": str(tmp_path / "good-installer"), "K3S_BIN_DIR": str(tmp_path / "good-bin"), "ETC_DIR": str(tmp_path / "good-etc"), "SYSTEMD_DIR": str(tmp_path / "good-systemd"), "TEST_K3S_SHA": hashlib.sha256(binary).hexdigest(), "TEST_INSTALL_SHA": hashlib.sha256(installer).hexdigest(), "SH_LOG": str(tmp_path / "good-sh.log")})
    (tmp_path / "good-bin").mkdir()
    result = run_bootstrap(tmp_path, "K3S_SHA256=$TEST_K3S_SHA K3S_INSTALL_SHA256=$TEST_INSTALL_SHA install_k3s", env)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "good-bin/k3s").exists()
    assert "install.sh" in (tmp_path / "good-sh.log").read_text()


def test_bootstrap_secrets_never_in_argv_or_output(tmp_path):
    env, bindir = shell_env(tmp_path); stub_kubectl(bindir)
    write_stub(bindir / "openssl", 'printf OPENSSL-CANARY\n')
    result = run_bootstrap(tmp_path, "secret_dir; ensure_pg_secret", env, "ADMIN-PROMPT-CANARY\nADMIN-PROMPT-CANARY\n")
    assert result.returncode == 0, result.stderr
    calls = pathlib.Path(env["CALL_LOG"]).read_text()
    assert "create secret generic stock-demo-pg" in calls
    assert "create secret generic tw-stock-demo-grafana-datasource" in calls
    assert "create secret generic grafana-admin" in calls
    captured = b"".join(p.read_bytes() for p in pathlib.Path(env["CAPTURE_DIR"]).iterdir())
    for canary in (b"OPENSSL-CANARY", b"ADMIN-PROMPT-CANARY"):
        assert canary in captured
        assert canary.decode() not in calls
        assert canary.decode() not in result.stdout + result.stderr


def test_bootstrap_secret_rerun(tmp_path):
    env, bindir = shell_env(tmp_path, EXIST_PG="1", PG_B64=base64.b64encode(b"PG-EXISTING").decode(), GRAFANA_B64=base64.b64encode(b"GRAFANA-EXISTING").decode())
    stub_kubectl(bindir); write_stub(bindir / "openssl", 'echo invoked >> "$OPENSSL_LOG"; exit 99\n')
    env["OPENSSL_LOG"] = str(tmp_path / "openssl.log")
    result = run_bootstrap(tmp_path, "secret_dir; ensure_pg_secret", env, "ADMIN-EXISTING\nADMIN-EXISTING\n")
    assert result.returncode == 0, result.stderr
    assert not pathlib.Path(env["OPENSSL_LOG"]).exists()
    captured = b"".join(p.read_bytes() for p in pathlib.Path(env["CAPTURE_DIR"]).iterdir())
    assert b"GRAFANA-EXISTING" in captured
    absent, bin2 = shell_env(tmp_path / "absent"); stub_kubectl(bin2)
    write_stub(bin2 / "openssl", 'echo called >> "$OPENSSL_LOG"; printf OPENSSL-CANARY\n')
    absent["OPENSSL_LOG"] = str(tmp_path / "absent-openssl.log")
    result = run_bootstrap(tmp_path / "absent", "secret_dir; ensure_pg_secret", absent, "A\nA\n")
    assert result.returncode == 0, result.stderr
    assert len(pathlib.Path(absent["OPENSSL_LOG"]).read_text().splitlines()) == 2


def test_bootstrap_admin_password_rules(tmp_path):
    for i, prompts in enumerate(("\n\n", "FIRST\nSECOND\n")):
        case = tmp_path / f"bad-{i}"; case.mkdir()
        env, bindir = shell_env(case); stub_kubectl(bindir); write_stub(bindir / "openssl", 'printf OPENSSL-CANARY\n')
        result = run_bootstrap(case, "secret_dir; ensure_pg_secret", env, prompts)
        assert result.returncode != 0
        assert "create secret generic grafana-admin" not in pathlib.Path(env["CALL_LOG"]).read_text()
    good = tmp_path / "good"; good.mkdir()
    env, bindir = shell_env(good); stub_kubectl(bindir); write_stub(bindir / "openssl", 'printf OPENSSL-CANARY\n')
    result = run_bootstrap(good, "secret_dir; ensure_pg_secret", env, "NO-NEWLINE\nNO-NEWLINE\n")
    assert result.returncode == 0, result.stderr
    captured = b"".join(p.read_bytes() for p in pathlib.Path(env["CAPTURE_DIR"]).iterdir())
    assert b"NO-NEWLINE" in captured and b"NO-NEWLINE\n" not in captured


def test_bootstrap_kubeconfig_write(tmp_path):
    user = pwd.getpwuid(os.getuid())
    for mode in ("install", "renew-token"):
        case = tmp_path / mode; home = case / "home"; home.mkdir(parents=True)
        os_release = case / "os-release"; os_release.write_text("ID=ubuntu\n")
        env, bindir = shell_env(case, TEST_HOME=str(home), TOKEN_CANARY="TOKEN-PRIVATE-CANARY", SUDO_USER=user.pw_name, BOOTSTRAP_EUID="0", OS_RELEASE=str(os_release), TAIL_IP="100.100.1.2", IP_OUTPUT="", UFW_OUTPUT="Status: active")
        write_stub(bindir / "getent", 'printf "%s:x:1000:1000::%s:/bin/bash\\n" "$1" "$TEST_HOME"\n')
        stub_kubectl(bindir)
        stub = bindir / "kubectl"
        content = stub.read_text()
        stub.write_text(content.replace('\n', '\ncase " $* " in *" get secret cloudflared-token "*) echo "Error from server (NotFound)" >&2; exit 1 ;; esac\n', 1))
        write_stub(bindir / "date", 'printf expiry-date\\n\n')
        write_stub(bindir / "uname", 'printf "x86_64\\n"\n')
        write_stub(bindir / "tailscale", r'''case "$*" in
  "ip -4") printf '%s\n' '100.100.1.2' ;;
  "status --json --peers=false") printf '%s\n' '{"Self":{"DNSName":"demo.example-tailnet.ts.net."},"CertDomains":["demo.example-tailnet.ts.net"]}' ;;
  "serve status --json") printf '%s\n' '{"TCP":{"443":{"HTTPS":true}},"Web":{"demo.example-tailnet.ts.net:443":{"Handlers":{"/":{"Proxy":"http://100.100.1.2:30300"}}}}}' ;;
  "serve --bg "*) : ;;
  *) exit 1 ;;
esac
''')
        write_stub(bindir / "timeout", 'shift; "$@"\n')
        write_stub(bindir / "curl", 'exit 0\n')
        write_stub(bindir / "ip", 'printf "%s\\n" "$IP_OUTPUT"\n')
        write_stub(bindir / "ufw", 'case "$*" in status) printf "%s\\n" "$UFW_OUTPUT" ;; *) exit 0 ;; esac\n')
        write_stub(bindir / "sudo", 'exit 1\n')
        if mode == "install":
            env.update({"ETC_DIR": str(case / "etc"), "APPARMOR_ENABLED_FILE": str(case / "aa-enabled"), "APPARMOR_PROFILES_FILE": str(case / "aa-profiles")})
            (case / "aa-enabled").write_text("Y\n")
            write_stub(bindir / "apparmor_parser", 'printf "stock-demo-default (enforce)\\n" >> "$APPARMOR_PROFILES_FILE"\n')
            write_stub(bindir / "k3s", 'printf "k3s version v1.37.3+k3s1\\n"\n')
            write_stub(bindir / "openssl", 'printf OPENSSL-CANARY\n')
            command = "install_host"
        else:
            command = "renew_token"
        assert str(home).startswith(str(tmp_path))
        result = run_bootstrap(case, command, env, "ADMIN-CANARY\nADMIN-CANARY\n" if mode == "install" else None)
        assert result.returncode == 0, result.stderr
        config = home / ".kube/config"
        assert config.exists() and stat.S_IMODE(config.stat().st_mode) == 0o600
        assert stat.S_IMODE((home / ".kube").stat().st_mode) == 0o700
        assert config.stat().st_uid == os.getuid()
        assert "TOKEN-PRIVATE-CANARY" in config.read_text()
        assert "TOKEN-PRIVATE-CANARY" not in pathlib.Path(env["CALL_LOG"]).read_text()
        assert "TOKEN-PRIVATE-CANARY" not in result.stdout + result.stderr


def test_bootstrap_preflight_refuses(tmp_path):
    bindir = tmp_path / "bin"; bindir.mkdir()
    os_release = tmp_path / "os-release"; os_release.write_text("ID=ubuntu\n")
    common = {"OS_RELEASE": str(os_release), "BOOTSTRAP_EUID": "0", "SUDO_USER": "operator", "TAIL_IP": "100.100.1.2", "IP_OUTPUT": "", "UFW_OUTPUT": "Status: active", "SUDO_MODE": "nopasswd"}
    write_stub(bindir / "uname", 'printf "%s\\n" "${UNAME_OUT:-x86_64}"\n')
    write_stub(bindir / "tailscale", '[[ ${TAIL_FAIL:-0} == 0 ]] || exit 1; printf "%s\\n" "$TAIL_IP"\n')
    write_stub(bindir / "ip", 'printf "%s\\n" "$IP_OUTPUT"\n')
    write_stub(bindir / "ufw", 'printf "%s\\n" "$UFW_OUTPUT"\n')
    write_stub(bindir / "sudo", r'''
case " $* " in *" -k "*) [[ ${SUDO_MODE:-nopasswd} == nopasswd ]] && exit 0 || exit 1 ;; *) exit 1 ;; esac
''')
    (tmp_path / "debian").write_text("ID=debian\n")
    cases = [({"OS_RELEASE": str(tmp_path / "debian")}, "Ubuntu required"), ({"UNAME_OUT": "aarch64"}, "x86_64 required"), ({"BOOTSTRAP_EUID": "501"}, "run as root through sudo"), ({"SUDO_USER": ""}, "run as root through sudo"), ({"TAIL_FAIL": "1"}, "Tailscale IPv4 unavailable"), ({"TAIL_IP": "192.0.2.4"}, "outside 100.64.0.0/10"), ({"IP_OUTPUT": "2: eth0 inet 100.100.0.3/24 scope global eth0"}, "another interface has a tailnet-range address"), ({"UFW_OUTPUT": "Status: inactive"}, "ufw must be active"), ({"SUDO_MODE": "nopasswd"}, "passwordless sudo")]
    for override, message in cases:
        env = os.environ.copy(); env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", **common, **override, "BOOTSTRAP": str(HOST / "bootstrap.sh")})
        result = subprocess.run(["/bin/bash", "-c", 'source "$BOOTSTRAP"; preflight'], cwd=ROOT, env=env, text=True, capture_output=True)
        assert result.returncode != 0 and message in result.stderr, (message, result.stdout, result.stderr)
    write_stub(bindir / "sudo", r'''
case " $* " in *" -k "*) exit 1 ;; *) exit 0 ;; esac
''')
    env = os.environ.copy(); env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", **common, "SUDO_MODE": "cached-only", "BOOTSTRAP": str(HOST / "bootstrap.sh")})
    result = subprocess.run(["/bin/bash", "-c", 'source "$BOOTSTRAP"; preflight; printf "%s" "$TS_IP"'], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "100.100.1.2"


def test_check_cluster_skips_egress_when_probe_not_ready(tmp_path):
    (tmp_path / "aa-profiles").write_text("stock-demo-default (enforce)\n")
    env, bindir = shell_env(tmp_path, BOOTSTRAP_EUID="0", FAIL_KGI="1", EGRESS_OPEN="0", APPARMOR_PROFILES_FILE=str(tmp_path / "aa-profiles"))
    write_stub(bindir / "tailscale", r'''case "$*" in
  "ip -4") printf '%s\n' '100.100.1.2' ;;
  "status --json --peers=false") printf '%s\n' '{"Self":{"DNSName":"demo.example-tailnet.ts.net."},"CertDomains":["demo.example-tailnet.ts.net"]}' ;;
  "serve status --json") printf '%s\n' '{"TCP":{"443":{"HTTPS":true}},"Web":{"demo.example-tailnet.ts.net:443":{"Handlers":{"/":{"Proxy":"http://100.100.1.2:30300"}}}}}' ;;
  "serve --bg "*) : ;;
  *) exit 1 ;;
esac
''')
    write_stub(bindir / "kubectl", r'''
printf '%s\n' "$*" >> "$CALL_LOG"
case " $* " in
  *" get secret cloudflared-token "*) echo "Error from server (NotFound)" >&2; exit 1 ;;
  *"-n demo-edge"*" exec "*" nc "*) exit 1 ;;
  *" wait "*) case "$*" in *"-n kgi-collector"*) [[ ${FAIL_KGI:-0} == 0 ]] ;; *) exit 0 ;; esac ;;
  *" exec "*"nslookup"*) exit 0 ;;
  *" exec "*"nc -z -w 5 1.1.1.1 443"*) case "$*" in *"-n kgi-collector"*) [[ ${EGRESS_OPEN:-0} == 1 ]] ;; *) exit 0 ;; esac ;;
  *" apply "*"--dry-run=server"*)
    body=$(cat)
    case "$body" in *"hostNetwork: true"*|*"hostPort: 80"*|*"hostPath:"*|*"privileged: true"*) exit 1 ;; *) exit 0 ;; esac
    ;;
  *) exit 0 ;;
esac
''')
    result = run_bootstrap(tmp_path, "check_cluster", env)
    assert result.returncode != 0
    assert "FAIL: kgi-collector probe pod not ready" in result.stdout
    assert "PASS: kgi-collector egress blocked" not in result.stdout
    assert "FAIL: kgi-collector DNS" not in result.stdout

    env["FAIL_KGI"] = "0"
    result = run_bootstrap(tmp_path, "check_cluster", env)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "PASS: kgi-collector egress blocked" in result.stdout


def test_deploy_order(tmp_path):
    bindir = tmp_path / "bin"; bindir.mkdir()
    write_stub(bindir / "kubectl", r'''
printf '%s\\n' "$*" >> "$CALL_LOG"
case " $* " in *" -f - "*) cat >/dev/null ;; esac
case " $* " in *" wait "*) [[ ${FAIL_WAIT:-0} == 0 ]] || exit 1 ;; esac
case " $* " in *" kustomize "*) printf 'apiVersion: v1\\nkind: ConfigMap\\nmetadata: {name: fake}\\n' ;; esac
''')
    write_stub(bindir / "git", r'''
case "$*" in
  *"rev-parse --show-toplevel") printf '%s\n' "$TEST_ROOT" ;;
  *"status --porcelain") : ;;
  *"rev-parse HEAD") printf '0123456789012345678901234567890123456789\n' ;;
  *) exit 0 ;;
esac
''')
    env = os.environ.copy(); env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "CALL_LOG": str(tmp_path / "calls"), "FAIL_WAIT": "0", "TEST_ROOT": str(ROOT)})
    result = subprocess.run(["/bin/bash", str(HOST / "deploy.sh")], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    calls = pathlib.Path(env["CALL_LOG"]).read_text().splitlines()
    order = [next(i for i, call in enumerate(calls) if needle in call) for needle in ("delete job stock-demo-backfill", "phase!=backfill", "rollout status statefulset/stock-demo-pg", "rollout status deployment/grafana", "phase=backfill", "wait --for=condition=complete")]
    assert order == sorted(order)
    assert any("rollout restart deployment/grafana" in call for call in calls)
    pathlib.Path(env["CALL_LOG"]).unlink(); env["FAIL_WAIT"] = "1"
    result = subprocess.run(["/bin/bash", str(HOST / "deploy.sh")], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode != 0
    assert "logs job/stock-demo-backfill" in pathlib.Path(env["CALL_LOG"]).read_text()


def test_deploy_order_survives_slow_manifest_writer(tmp_path):
    bindir = tmp_path / "bin"; bindir.mkdir()
    write_stub(bindir / "kubectl", r'''
printf '%s\\n' "$*" >> "$CALL_LOG"
case " $* " in *" -f - "*) cat >/dev/null ;; esac
case " $* " in *" wait "*) [[ ${FAIL_WAIT:-0} == 0 ]] || exit 1 ;; esac
case " $* " in *" kustomize "*) sleep 0.3; printf 'apiVersion: v1\\nkind: ConfigMap\\nmetadata: {name: fake}\\n' ;; esac
''')
    write_stub(bindir / "git", r'''
case "$*" in
  *"rev-parse --show-toplevel") printf '%s\n' "$TEST_ROOT" ;;
  *"status --porcelain") : ;;
  *"rev-parse HEAD") printf '0123456789012345678901234567890123456789\n' ;;
  *) exit 0 ;;
esac
''')
    env = os.environ.copy(); env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "CALL_LOG": str(tmp_path / "calls"), "FAIL_WAIT": "0", "TEST_ROOT": str(ROOT)})
    result = subprocess.run(["/bin/bash", str(HOST / "deploy.sh")], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    calls = pathlib.Path(env["CALL_LOG"]).read_text().splitlines()
    order = [next(i for i, call in enumerate(calls) if needle in call) for needle in ("delete job stock-demo-backfill", "phase!=backfill", "rollout status statefulset/stock-demo-pg", "rollout status deployment/grafana", "phase=backfill", "wait --for=condition=complete")]
    assert order == sorted(order)


def test_demo_host_files_have_no_host_identifiers():
    allowed_ips = {"10.42.0.0/16", "10.43.0.0/16", "100.64.0.0/10", "127.0.0.1", "1.1.1.1", "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22"}
    allowed_hosts = {"github.com", "raw.githubusercontent.com", "grafana.com", "kustomize.config.k8s.io", "monitoring.coreos.com", "networking.k8s.io", "rbac.authorization.k8s.io", "kubernetes.io", "sys.argv"}
    for p in HOST.rglob("*"):
        if not p.is_file():
            continue
        text = p.read_text()
        for ip in re.findall(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d+)?", text):
            assert ip in allowed_ips, (p, ip)
        for host in re.findall(r"(?<![\w/@.-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?![\w.-])", text.lower()):
            assert host in allowed_hosts or host.endswith(".svc") or host.endswith(".svc.cluster.local") or host.endswith((".k8s.io", ".kubernetes.io")) or host.endswith((".yaml", ".sh", ".conf", ".md", ".service", ".py", ".sql", ".json", ".dump", ".partial")), (p, host)


def test_bootstrap_shellcheck():
    cmd = shutil.which("shellcheck")
    if not cmd:
        if os.environ.get("REQUIRE_SHELLCHECK") == "1":
            pytest.fail("shellcheck is required")
        pytest.skip("shellcheck is not installed")
    subprocess.run([cmd, "-S", "warning", str(HOST / "bootstrap.sh"), str(HOST / "deploy.sh")], check=True)
