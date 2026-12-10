import hashlib
import os
import pathlib
import re
import shutil
import stat
import subprocess

import pytest

from test_demo_host import (ROOT, HOST, build_overlay, build_root, capture_restore_job,
                            docs, run_bootstrap, shell_env, write_stub)

PROFILE = HOST / 'apparmor/stock-demo-default'
FIXTURE = ROOT / 'tests/fixtures/containerd-apparmor-template-v2.3.8-k3s1.tmpl'
AA = {'type': 'Localhost', 'localhostProfile': 'stock-demo-default'}


def rules(text):
    return [line for raw in text.splitlines() if (line := re.sub(r'\s+# .*$', '', raw).strip()) and (not line.startswith('#') or line.startswith('#include '))]


def test_profile_matches_upstream_template():
    body = FIXTURE.read_text().split('---\n', 1)[1]
    body = re.sub(r'{{if .RootlessKit}}.*?{{end}}', '', body, flags=re.S)
    body = body.replace('{{if .Abi}}', '').replace('{{.Abi}}', 'abi/3.0').replace('{{end}}', '', 1)
    body = re.sub(r'{{range \$value := .Imports}}.*?{{end}}', '#include <tunables/global>', body, flags=re.S)
    body = re.sub(r'{{range \$value := .InnerImports}}.*?{{end}}', '  #include <abstractions/base>', body, flags=re.S)
    body = body.replace('{{.Name}}', 'stock-demo-default').replace('{{.DaemonProfile}}', 'unconfined')
    assert rules(body) == rules(PROFILE.read_text())


def test_fixture_is_the_pinned_upstream_text():
    header, body = FIXTURE.read_bytes().split(b'---\n', 1)
    assert b'v2.3.8-k3s1' in header and b'c10d8e0f65ad' in header
    assert hashlib.sha256(body).hexdigest() == '29879e00ad9769cafd1ba401b422e2ee426752dc56e2dff5531a9fca59533251'
    assert body.count(b'peer={{.Name}}//&unconfined,') == 2


def pod_spec(d):
    if d['kind'] == 'Pod': return d['spec']
    if d['kind'] == 'CronJob': return d['spec']['jobTemplate']['spec']['template']['spec']
    if d['kind'] in {'Deployment', 'ReplicaSet', 'StatefulSet', 'DaemonSet', 'Job'}: return d['spec']['template']['spec']
    return None


def test_every_demo_pod_template_uses_profile():
    raw = sum((docs(ROOT / p) for p in ('deploy/postgres.yaml', 'deploy/jobs.yaml', 'deploy/live.yaml', 'deploy/demo-host/app/grafana.yaml', 'deploy/demo-host/app/pg-backup.yaml')), [])
    seen = set()
    for item in build_overlay():
        pod = pod_spec(item)
        if pod is None: continue
        name = item['metadata']['name']; seen.add(name)
        base = next(x for x in raw if x['kind'] == item['kind'] and x['metadata']['name'] == name)
        sc = dict(pod.get('securityContext', {})); assert sc.pop('appArmorProfile') == AA
        assert sc == pod_spec(base).get('securityContext', {})
        assert all('appArmorProfile' not in c.get('securityContext', {}) for c in pod.get('containers', []) + pod.get('initContainers', []))
    assert seen == {'stock-demo-pg', 'stock-demo-backfill', 'stock-demo-daily', 'grafana', 'stock-demo-pg-backup'}


def test_base_manifests_have_no_apparmor():
    for path in ('deploy/postgres.yaml', 'deploy/jobs.yaml', 'deploy/live.yaml'):
        assert 'appArmorProfile' not in (ROOT / path).read_text()
    assert 'appArmorProfile' not in str(build_root())
    assert 'appArmorProfile' in str(build_overlay())


def test_restore_job_uses_profile(tmp_path):
    _, manifest = capture_restore_job(tmp_path)
    pod = pod_spec(manifest); sc = dict(pod['securityContext'])
    assert sc.pop('appArmorProfile') == AA
    assert sc == {'runAsNonRoot': True, 'runAsUser': 70, 'runAsGroup': 70, 'fsGroup': 70, 'seccompProfile': {'type': 'RuntimeDefault'}}
    assert all('appArmorProfile' not in c.get('securityContext', {}) for c in pod['containers'] + pod.get('initContainers', []))


def setup_install(tmp_path, mode='ok'):
    env, bindir = shell_env(tmp_path, ETC_DIR=tmp_path/'etc', APPARMOR_ENABLED_FILE=tmp_path/'enabled', APPARMOR_PROFILES_FILE=tmp_path/'profiles')
    assert pathlib.Path(env['ETC_DIR']) == tmp_path/'etc' and env['PATH'].split(os.pathsep)[0] == str(bindir)
    pathlib.Path(env['APPARMOR_ENABLED_FILE']).write_text('N\n' if mode == 'disabled' else 'Y\n')
    pathlib.Path(env['APPARMOR_PROFILES_FILE']).write_text('stock-demo-default (complain)\n' if mode == 'complain' else '')
    if mode == 'absent': pathlib.Path(env['APPARMOR_ENABLED_FILE']).unlink()
    if mode != 'missing':
        write_stub(bindir/'apparmor_parser', '''printf 'parser %s\\n' "$*" >> "$CALL_LOG"
if [[ $1 == -Q && ${MODE:-} == compile ]]; then exit 1; fi
if [[ $1 == -r && ${MODE:-} == load ]]; then exit 1; fi
if [[ $1 == -r && ${MODE:-} == ok ]]; then printf 'stock-demo-default (enforce)\\n' > "$APPARMOR_PROFILES_FILE"; fi
''')
    else:
        env['PATH'] = os.pathsep.join(p for p in env['PATH'].split(os.pathsep) if not (pathlib.Path(p)/'apparmor_parser').exists())
        assert shutil.which('apparmor_parser', path=env['PATH']) is None
    env['MODE'] = mode
    write_stub(bindir/'k3s', 'printf "k3s %s\\n" "$*" >> "$CALL_LOG"; printf "k3s version v1.37.3+k3s1\\n"\n')
    write_stub(bindir/'kubectl', 'printf "kubectl %s\\n" "$*" >> "$CALL_LOG"\ncase " $* " in *" get secret cloudflared-token "*) echo "Error from server (NotFound)" >&2; exit 1 ;; esac\n')
    return env


def test_bootstrap_installs_and_loads_profile_before_platform(tmp_path):
    env = setup_install(tmp_path)
    result = run_bootstrap(tmp_path, 'preflight() { :; }; ensure_pg_secret() { :; }; write_deployer_kubeconfig() { :; }; install_tailscale_serve() { :; }; ufw() { :; }; install_host', env)
    assert result.returncode == 0, result.stderr
    installed = pathlib.Path(env['ETC_DIR'])/'apparmor.d/stock-demo-default'
    assert list(installed.parent.iterdir()) == [installed]
    assert stat.S_IMODE(installed.stat().st_mode) == 0o644 and installed.read_bytes() == PROFILE.read_bytes()
    calls = pathlib.Path(env['CALL_LOG']).read_text().splitlines()
    assert calls[:2] == [f'parser -Q -K {PROFILE}', f'parser -r {installed}']
    assert next(i for i, c in enumerate(calls) if c.startswith('k3s ')) < next(i for i, c in enumerate(calls) if 'platform/namespaces.yaml' in c)


@pytest.mark.parametrize('mode', ['disabled', 'absent', 'missing', 'compile', 'load', 'unloaded', 'complain', 'ok'])
def test_bootstrap_fails_closed_without_apparmor(tmp_path, mode):
    env = setup_install(tmp_path, mode)
    result = run_bootstrap(tmp_path, 'preflight() { :; }; ensure_pg_secret() { :; }; write_deployer_kubeconfig() { :; }; install_tailscale_serve() { :; }; ufw() { :; }; install_host', env)
    calls = pathlib.Path(env['CALL_LOG']).read_text() if pathlib.Path(env['CALL_LOG']).exists() else ''
    assert (result.returncode == 0) == (mode == 'ok')
    if mode != 'ok':
        assert 'k3s ' not in calls and 'platform/' not in calls
        if mode in {'disabled', 'absent', 'missing', 'compile'}: assert not (tmp_path/'etc/apparmor.d').exists()


def test_check_reports_profile_and_signal(tmp_path):
    env, bindir = shell_env(tmp_path, APPARMOR_PROFILES_FILE=tmp_path/'profiles', SIGNAL_FAIL='0')
    (tmp_path/'profiles').write_text('stock-demo-default (enforce)\n')
    write_stub(bindir/'tailscale', r'''case "$*" in
  "ip -4") printf '%s\n' '100.100.1.2' ;;
  "status --json --peers=false") printf '%s\n' '{"Self":{"DNSName":"demo.example-tailnet.ts.net."},"CertDomains":["demo.example-tailnet.ts.net"]}' ;;
  "serve status --json") printf '%s\n' '{"TCP":{"443":{"HTTPS":true}},"Web":{"demo.example-tailnet.ts.net:443":{"Handlers":{"/":{"Proxy":"http://100.100.1.2:30300"}}}}}' ;;
  "serve --bg "*) : ;;
  *) exit 1 ;;
esac
''')
    write_stub(bindir/'kubectl', r'''printf '%s\n' "$*" >> "$CALL_LOG"
case " $* " in
  *" get secret cloudflared-token "*) echo "Error from server (NotFound)" >&2; exit 1 ;;
  *"-n demo-edge"*" exec "*" nc "*) exit 1 ;;
  *" apply -f "*) for arg in "$@"; do [[ $arg == *demo-netcheck* ]] && cp "$arg" "$CAPTURE_DIR/$(basename "$arg")"; done ;;
  *" exec "*" sh -c "*) printf '%s' "${!#}" > "$CAPTURE_DIR/signal"; exit "$SIGNAL_FAIL" ;;
  *"-n kgi-collector"*" exec "*" nc "*) exit 1 ;;
  *" apply "*"--dry-run=server"*) body=$(cat); case "$body" in *"hostNetwork: true"*|*"hostPort: 80"*|*"hostPath:"*|*"privileged: true"*) exit 1 ;; esac ;;
esac
exit 0
''')
    result = run_bootstrap(tmp_path, 'check_cluster', env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS: stock-demo in-container signal' in result.stdout and 'PASS: AppArmor profile stock-demo-default loaded' in result.stdout
    import yaml
    stock = yaml.safe_load((tmp_path/'stdin/demo-netcheck-stock-demo.yaml').read_text())
    kgi = yaml.safe_load((tmp_path/'stdin/demo-netcheck-kgi-collector.yaml').read_text())
    assert stock['spec']['securityContext']['appArmorProfile'] == AA and 'appArmorProfile' not in kgi['spec']['securityContext']
    assert subprocess.run(['/bin/sh', '-c', (tmp_path/'stdin/signal').read_text()], timeout=10).returncode == 0
    env['SIGNAL_FAIL'] = '1'; result = run_bootstrap(tmp_path, 'check_cluster', env)
    assert result.returncode != 0 and 'FAIL: stock-demo in-container signal' in result.stdout
    (tmp_path/'profiles').write_text(''); result = run_bootstrap(tmp_path, 'check_cluster', env)
    assert result.returncode != 0 and 'FAIL: AppArmor profile stock-demo-default loaded' in result.stdout


def test_profile_has_no_widening(tmp_path):
    assert [x for x in rules(PROFILE.read_text()) if 'unconfined' in x] == ['signal (receive) peer=unconfined,']*2 + ['signal (send,receive) peer=stock-demo-default//&unconfined,', 'ptrace (trace,tracedby,read,readby) peer=stock-demo-default//&unconfined,']
    assert 'complain' not in PROFILE.read_text()
    _, restore = capture_restore_job(tmp_path)
    for item in build_overlay() + [restore]:
        pod = pod_spec(item)
        if pod is not None: assert pod['securityContext']['appArmorProfile']['type'] == 'Localhost'
    for name in ('bootstrap.sh', 'deploy.sh'):
        text = (HOST/name).read_text()
        assert 'sysctl' not in text and 'apparmor_restrict_unprivileged_unconfined' not in text
