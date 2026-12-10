import json
import os
import pathlib
import re
import subprocess

import pytest

from test_demo_host import HOST, ROOT, build_overlay, build_root, run_bootstrap, shell_env, write_stub
from test_demo_host_install_remote import rig

NAME = 'demo.example-tailnet.ts.net'
IP = '100.100.1.2'
CONFIG = {'TCP': {'443': {'HTTPS': True}}, 'Web': {NAME + ':443': {'Handlers': {'/': {'Proxy': 'http://' + IP + ':30300'}}}}}


def test_readme_tagged_devices_note():
    readme = (HOST / 'README.md').read_text()
    lines = [line for line in readme.splitlines() if line.startswith('2. ') and 'grant `group:operator` ' in line]
    assert len(lines) == 1
    assert 'The grant matches user-owned devices only: a tagged device acts as its tag, not as its user, so it cannot open Grafana through this grant. Browse from a user-owned device, or use the Cloudflare link below.' in lines[0]
    assert set(re.findall(r'\btag:[A-Za-z0-9_-]+', readme)) == {'tag:kgi'}


def setup(tmp_path, **overrides):
    env, bindir = shell_env(tmp_path, NAME=NAME, TAIL_IP=IP, CONFIG=json.dumps(CONFIG), DNS=NAME + '.', DOMAINS=json.dumps([NAME]), CURL_RESULT='200 2 gzip', **overrides)
    write_stub(bindir / 'tailscale', r'''printf 'tailscale %s\n' "$*" >> "$CALL_LOG"
case "$*" in
 'ip -4') [[ ${IP_FAIL:-0} == 0 ]] || exit 1; printf '%s\n' "$TAIL_IP" ;;
 'status --json --peers=false') [[ ${BAD_JSON:-0} == 0 ]] || { echo '{'; exit; }; printf '{"Self":{"DNSName":%s},"CertDomains":%s}\n' "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$DNS")" "$DOMAINS" ;;
 'serve status --json') [[ ${STATUS_FAIL:-0} == 0 ]] || exit 1; if [[ -f $CAPTURE_DIR/wrong-target ]]; then printf '%s\n' "${CONFIG//30300/3000}"; else printf '%s\n' "$CONFIG"; fi ;;
 'serve --bg '*) [[ -z $(cat) ]] || exit 3; [[ $* == *:30300 ]] || : > "$CAPTURE_DIR/wrong-target"; exit "${SERVE_FAIL:-0}" ;;
 *) exit 1 ;;
esac
''')
    write_stub(bindir / 'timeout', 'printf "timeout %s\\n" "$*" >> "$CALL_LOG"; [[ ${TIMEOUT_FAIL:-0} == 0 ]] || exit 124; shift; "$@"\n')
    write_stub(bindir / 'curl', r'''printf 'curl %s\n' "$*" >> "$CALL_LOG"
count=$(cat "$CAPTURE_DIR/count" 2>/dev/null || printf 0); count=$((count+1)); printf '%s' "$count" > "$CAPTURE_DIR/count"
[[ $count -gt ${CURL_FAILS:-0} ]] || exit 7
printf '%s' "$CURL_RESULT"
''')
    write_stub(bindir / 'sleep', ':\n')
    return env


def install(tmp_path, env):
    return run_bootstrap(tmp_path, 'preflight() { TS_IP=$TAIL_IP; }; install_apparmor_profile() { :; }; install_k3s() { :; }; ufw() { :; }; kubectl() { :; }; write_platform() { :; }; secret_dir() { :; }; ensure_pg_secret() { :; }; write_deployer_kubeconfig() { echo kubeconfig >> "$CALL_LOG"; }; install_host', env, 'CANARY')


def test_grafana_gzip_enabled_on_demo_host_only():
    def values(items):
        return [e for x in items if x['kind'] == 'Deployment' and x['metadata']['name'] == 'grafana' for c in x['spec']['template']['spec']['containers'] for e in c.get('env', []) if e['name'] == 'GF_SERVER_ENABLE_GZIP']
    assert values(build_overlay()) == [{'name': 'GF_SERVER_ENABLE_GZIP', 'value': 'true'}]
    assert values(build_root()) == []


def test_install_configures_tailnet_https_serve(tmp_path):
    env = setup(tmp_path); r = install(tmp_path, env)
    assert r.returncode == 0, r.stderr
    calls = pathlib.Path(env['CALL_LOG']).read_text().splitlines()
    expected = f'timeout 60 tailscale serve --bg --https=443 http://{IP}:30300'
    assert calls.index('kubeconfig') < calls.index(expected)
    curl = next(c for c in calls if c.startswith('curl '))
    assert f'--resolve {NAME}:443:{IP}' in curl and f'https://{NAME}/' in curl
    assert not re.search(r'(^| )(?:-k|--insecure)( |$)', curl)
    assert not any('funnel' in c for c in calls)


@pytest.mark.parametrize('case', ['null', 'missing', 'serve', 'timeout', 'funnel', 'proxy', 'port', 'https', 'https_number', 'web', 'foreground', 'services', 'curl', 'retry', 'valid'])
def test_install_fails_closed(tmp_path, case):
    env = setup(tmp_path); config = json.loads(json.dumps(CONFIG))
    if case == 'null': env['DOMAINS'] = 'null'
    if case == 'missing': env['DOMAINS'] = '[]'
    if case == 'serve': env['SERVE_FAIL'] = '1'
    if case == 'timeout': env['TIMEOUT_FAIL'] = '1'
    if case == 'funnel': config['AllowFunnel'] = {NAME + ':443': True}
    if case == 'proxy': config['Web'][NAME + ':443']['Handlers']['/']['Proxy'] = 'http://' + IP + ':3000'
    if case == 'port': config['TCP']['80'] = {'HTTP': True}
    if case == 'https': config['TCP']['443']['HTTPS'] = False
    if case == 'https_number': config['TCP']['443']['HTTPS'] = 1
    if case == 'web': config['Web']['other:443'] = {}
    if case == 'foreground': config['Foreground'] = {'x': {}}
    if case == 'services': config['Services'] = {'x': {}}
    env['CONFIG'] = json.dumps(config)
    if case == 'curl': env['CURL_FAILS'] = '3'
    if case == 'retry': env['CURL_FAILS'] = '1'
    r = install(tmp_path, env); calls = pathlib.Path(env['CALL_LOG']).read_text()
    assert (r.returncode == 0) == (case in ('valid', 'retry')), r.stderr
    if case in ('null', 'missing'): assert 'HTTPS Certificates' in r.stderr and 'serve --bg' not in calls
    if case == 'curl': assert calls.count('curl ') == 3 and 'certificate not ready' in r.stderr
    if case == 'retry': assert calls.count('curl ') == 2


def test_check_reports_serve_and_funnel(tmp_path):
    env = setup(tmp_path); env['APPARMOR_PROFILES_FILE'] = str(tmp_path / 'profiles'); (tmp_path / 'profiles').write_text('stock-demo-default (enforce)\n')
    bindir = pathlib.Path(env['PATH'].split(os.pathsep)[0])
    write_stub(bindir / 'kubectl', r'''case " $* " in *" get secret cloudflared-token "*) echo "Error from server (NotFound)" >&2; exit 1 ;; *"-n demo-edge"*" exec "*" nc "*) exit 1 ;; *"-n kgi-collector"*" exec "*" nc "*) exit 1 ;; *"--dry-run=server"*) body=$(cat); case "$body" in *"hostNetwork: true"*|*"hostPort: 80"*|*"hostPath:"*|*"privileged: true"*) exit 1 ;; esac ;; esac
exit 0
''')
    line = 'Tailscale Serve is the tailnet-only HTTPS proxy (Funnel off)'
    for override in ({}, {'CONFIG': json.dumps({**CONFIG, 'AllowFunnel': {NAME + ':443': True}})}, {'STATUS_FAIL': '1'}, {'CONFIG': '{'}, {'IP_FAIL': '1'}):
        e = {**env, **override}; r = run_bootstrap(tmp_path, 'check_cluster', e)
        assert ('PASS: ' if not override else 'FAIL: ') + line in r.stdout
        assert (r.returncode == 0) == (not override)


@pytest.mark.parametrize('result,extra,passes', [('200 2 gzip', {}, (True, True)), ('200 1.1 gzip', {}, (False, True)), ('200 2 ', {}, (True, False)), ('502 2 gzip', {}, (False, False)), ('', {'CURL_FAILS': '1'}, (False, False)), ('', {'DNS': 'bad'}, (False, False))])
def test_browser_check(tmp_path, result, extra, passes):
    env = setup(tmp_path); env.update(extra); env['CURL_RESULT'] = result
    r = subprocess.run(['/bin/bash', str(HOST / 'deploy.sh'), 'browser-check'], cwd=ROOT, env=env, text=True, capture_output=True)
    lines = r.stdout.splitlines(); assert len(lines) == 2
    assert tuple(x.startswith('PASS:') for x in lines) == passes
    assert (r.returncode == 0) == all(passes)
    calls = pathlib.Path(env['CALL_LOG']).read_text()
    if extra.get('DNS') != 'bad':
        assert f'--http2 --resolve {NAME}:443:{IP}' in calls and f'https://{NAME}/api/health' in calls
        assert not re.search(r'(^| )(?:-k|--insecure)( |$)', calls)


def test_install_remote_runs_browser_check(tmp_path):
    for case in ('ok', 'fail'):
        x = rig(tmp_path / case); r = x.invoke('--skip-install', **({'DEPLOY_FAIL': 'browser-check'} if case == 'fail' else {}))
        verbs = [c[1] for c in x.bash_calls() if c[0].endswith('deploy.sh')]
        assert verbs.index('status') < verbs.index('browser-check')
        assert (r.returncode == 0) == (case == 'ok')
        if case == 'fail': assert 'FAIL (rc 24)' in r.stdout


@pytest.mark.parametrize('name', ['evil;rm -rf /.ts.net.', '-x.tail.ts.net.', 'demo.ts.net.', '', 'INVALID_JSON', NAME + '.'])
def test_tailnet_name_rejects_bad_values(tmp_path, name):
    env = setup(tmp_path); env['DNS'] = name
    if name == 'INVALID_JSON': env['BAD_JSON'] = '1'
    r = run_bootstrap(tmp_path, 'tailnet_name', env)
    assert (r.returncode == 0) == (name == NAME + '.')
    if r.returncode == 0: assert r.stdout.strip() == NAME


def test_no_funnel_in_scripts():
    for p in HOST.glob('*.sh'):
        assert not re.search(r'\bfunnel\b|--funnel', p.read_text())
