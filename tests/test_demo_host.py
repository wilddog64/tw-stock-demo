import base64
import hashlib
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
    paths = {item.removeprefix("../../../") for item in overlay["resources"] if item not in {"grafana.yaml", "dashboard-provider.yaml"}}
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
    raw = "\n".join(p.read_text() for p in [HOST / "app/grafana.yaml", HOST / "platform/namespaces.yaml", HOST / "platform/kgi-collector-netpol.yaml", HOST / "platform/deployer-rbac.yaml"])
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


def write_stub(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + content)
    path.chmod(0o755)


def shell_env(tmp_path, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    capture = tmp_path / "stdin"
    capture.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "BOOTSTRAP": str(HOST / "bootstrap.sh"), "CALL_LOG": str(tmp_path / "calls"), "CAPTURE_DIR": str(capture), "TMPDIR": str(tmp_path), "HOME": str(tmp_path)})
    env.update({k: str(v) for k, v in extra.items()})
    return env, bindir


def run_bootstrap(tmp_path, command, env, input_text=None):
    return subprocess.run(["/bin/bash", "-c", 'source "$BOOTSTRAP"; ' + command], cwd=ROOT, env=env, input=input_text, text=True, capture_output=True)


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
        write_stub(bindir / "date", 'printf expiry-date\\n\n')
        write_stub(bindir / "uname", 'printf "x86_64\\n"\n')
        write_stub(bindir / "tailscale", 'printf "%s\\n" "$TAIL_IP"\n')
        write_stub(bindir / "ip", 'printf "%s\\n" "$IP_OUTPUT"\n')
        write_stub(bindir / "ufw", 'case "$*" in status) printf "%s\\n" "$UFW_OUTPUT" ;; *) exit 0 ;; esac\n')
        write_stub(bindir / "sudo", 'exit 1\n')
        if mode == "install":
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
    env, bindir = shell_env(tmp_path, BOOTSTRAP_EUID="0", FAIL_KGI="1", EGRESS_OPEN="0")
    write_stub(bindir / "kubectl", r'''
printf '%s\n' "$*" >> "$CALL_LOG"
case " $* " in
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
case " $* " in *" wait "*) [[ ${FAIL_WAIT:-0} == 0 ]] || exit 1 ;; esac
case " $* " in *" kustomize "*) printf 'apiVersion: v1\\nkind: ConfigMap\\nmetadata: {name: fake}\\n' ;; esac
''')
    env = os.environ.copy(); env.update({"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}", "CALL_LOG": str(tmp_path / "calls"), "FAIL_WAIT": "0"})
    result = subprocess.run(["/bin/bash", str(HOST / "deploy.sh")], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    calls = pathlib.Path(env["CALL_LOG"]).read_text().splitlines()
    order = [next(i for i, call in enumerate(calls) if needle in call) for needle in ("delete job stock-demo-backfill", "phase!=backfill", "rollout status statefulset/stock-demo-pg", "rollout status deployment/grafana", "phase=backfill", "wait --for=condition=complete")]
    assert order == sorted(order)
    pathlib.Path(env["CALL_LOG"]).unlink(); env["FAIL_WAIT"] = "1"
    result = subprocess.run(["/bin/bash", str(HOST / "deploy.sh")], cwd=ROOT, env=env, text=True, capture_output=True)
    assert result.returncode != 0
    assert "logs job/stock-demo-backfill" in pathlib.Path(env["CALL_LOG"]).read_text()


def test_demo_host_files_have_no_host_identifiers():
    allowed_ips = {"10.42.0.0/16", "10.43.0.0/16", "100.64.0.0/10", "127.0.0.1", "1.1.1.1"}
    allowed_hosts = {"github.com", "raw.githubusercontent.com", "grafana.com", "kustomize.config.k8s.io", "monitoring.coreos.com", "networking.k8s.io", "rbac.authorization.k8s.io", "kubernetes.io", "sys.argv"}
    for p in HOST.rglob("*"):
        if not p.is_file():
            continue
        text = p.read_text()
        for ip in re.findall(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d+)?", text):
            assert ip in allowed_ips, (p, ip)
        for host in re.findall(r"(?<![\w/@.-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?![\w.-])", text.lower()):
            assert host in allowed_hosts or host.endswith(".svc") or host.endswith(".svc.cluster.local") or host.endswith((".k8s.io", ".kubernetes.io")) or host.endswith((".yaml", ".sh", ".conf", ".md", ".service", ".py", ".sql", ".json")), (p, host)


def test_bootstrap_shellcheck():
    cmd = shutil.which("shellcheck")
    if not cmd:
        if os.environ.get("REQUIRE_SHELLCHECK") == "1":
            pytest.fail("shellcheck is required")
        pytest.skip("shellcheck is not installed")
    subprocess.run([cmd, "-S", "warning", str(HOST / "bootstrap.sh"), str(HOST / "deploy.sh")], check=True)
