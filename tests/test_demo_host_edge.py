import os
import pathlib
import pty
import re
import select
import subprocess


from test_demo_host import HOST, docs, run_bootstrap, shell_env, write_stub

RANGES = set('173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22'.split())


def test_edge_manifests_locked_down():
    objects = docs(HOST/'platform/edge.yaml')
    assert objects[0]['kind'] == 'Namespace' and objects[0]['metadata']['labels']['pod-security.kubernetes.io/enforce'] == 'restricted'
    policies = {x['metadata']['name']: x['spec'] for x in objects[1:]}
    assert set(policies) == {'default-deny', 'allow-dns', 'allow-egress-cloudflare', 'allow-egress-grafana'}
    cf, graf = (policies['allow-egress-'+name] for name in ('cloudflare', 'grafana'))
    assert cf['podSelector'] == graf['podSelector'] == {'matchLabels': {'app': 'cloudflared'}}
    rule = cf['egress'][0]
    assert {x['ipBlock']['cidr'] for x in rule['to']} == RANGES and len(rule['to']) == 15
    assert rule['ports'] == [{'protocol': 'TCP', 'port': 7844}, {'protocol': 'TCP', 'port': 443}]
    assert graf['egress'][0]['to'] == [{'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'stock-demo'}}, 'podSelector': {'matchLabels': {'app': 'grafana'}}}]
    assert graf['egress'][0]['ports'] == [{'protocol': 'TCP', 'port': 3000}]
    d, = docs(HOST/'platform/edge-cloudflared.yaml'); assert d['kind'] == 'Deployment'
    spec = d['spec']; assert spec['replicas'] == 1 and spec['strategy'] == {'type': 'Recreate'}
    pod = spec['template']['spec']; c, = pod['containers']
    assert pod['automountServiceAccountToken'] is False
    assert pod['securityContext'] == {'runAsNonRoot': True, 'runAsUser': 65532, 'runAsGroup': 65532, 'fsGroup': 65532, 'seccompProfile': {'type': 'RuntimeDefault'}, 'appArmorProfile': {'type': 'Localhost', 'localhostProfile': 'stock-demo-default'}}
    assert c['image'] == 'cloudflare/cloudflared:2026.12.0@sha256:cfe98613e211b393c5dd7dfd7adc4d302a16d87d7601b5f193edf343cc1e0254'
    assert c['args'] == ['tunnel', '--no-autoupdate', '--metrics', ':2000', '--protocol', 'http2', 'run']
    assert c['env'] == [{'name': 'TUNNEL_TOKEN_FILE', 'value': '/etc/cloudflared/token'}]
    assert pod['volumes'] == [{'name': 'token', 'secret': {'secretName': 'cloudflared-token', 'defaultMode': 0o440}}]
    assert c['volumeMounts'] == [{'name': 'token', 'mountPath': '/etc/cloudflared', 'readOnly': True}]
    assert c['securityContext'] == {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}}
    assert c['readinessProbe']['httpGet'] == {'path': '/ready', 'port': 2000}
    assert c['resources'] == {'requests': {'cpu': '20m', 'memory': '32Mi'}, 'limits': {'cpu': '200m', 'memory': '128Mi'}}
    assert not any(k in str(d) for k in ('hostNetwork', 'hostPort', 'hostPath', 'NodePort'))


def test_write_platform_applies_edge_and_connector_only_with_secret(tmp_path):
    env, bindir = shell_env(tmp_path)
    write_stub(bindir/'kubectl', '''printf '%s\\n' "$*" >> "$CALL_LOG"
case "$*" in *"get secret cloudflared-token"*) case "$MODE" in missing) echo 'Error from server (NotFound)' >&2; exit 1;; error) echo Unauthorized >&2; exit 1;; esac;; esac
''')
    for mode in ('missing', 'found', 'error'):
        pathlib.Path(env['CALL_LOG']).unlink(missing_ok=True)
        r = run_bootstrap(tmp_path, 'write_platform', {**env, 'MODE': mode})
        calls = pathlib.Path(env['CALL_LOG']).read_text()
        assert (r.returncode == 0) == (mode != 'error')
        assert calls.index('namespaces.yaml') < calls.index('edge.yaml')
        assert ('edge-cloudflared.yaml' in calls) == (mode == 'found')
        assert ('rollout status' in calls) == (mode == 'found')


def test_tunnel_token_never_leaks(tmp_path):
    env, bindir = shell_env(tmp_path, BOOTSTRAP_EUID='0')
    write_stub(bindir/'kubectl', '''printf '%s\\n' "$*" >> "$CALL_LOG"
env >> "$CAPTURE_DIR/env"
case "$*" in *"create secret generic cloudflared-token"*) cat > "$CAPTURE_DIR/token"; printf 'secret';; *"apply -f -"*) cat >/dev/null;; esac
''')
    cmd = ['/bin/bash', str(HOST/'bootstrap.sh'), 'tunnel-token']
    r = subprocess.run(cmd, env=env, input='', text=True, capture_output=True)
    assert r.returncode and 'needs a terminal' in r.stderr and not pathlib.Path(env['CALL_LOG']).exists()
    def run_pty(value, overrides=None):
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(cmd[0], cmd, {**env, **(overrides or {})})
        output = b''
        while b'Cloudflare tunnel token: ' not in output:
            ready, _, _ = select.select([fd], [], [], 5)
            if not ready: break
            try:
                chunk = os.read(fd, 4096)
                if not chunk: break
                output += chunk
            except OSError: break
        if b'Cloudflare tunnel token: ' in output: os.write(fd, value.encode()+b'\n')
        while True:
            try:
                ready, _, _ = select.select([fd], [], [], 5)
                if not ready: break
                chunk = os.read(fd, 4096)
                if not chunk: break
                output += chunk
            except OSError: break
        _, status = os.waitpid(pid, 0); os.close(fd)
        return os.waitstatus_to_exitcode(status), output
    token = 'CANARY' + 'A'*46 + '+/'
    rc, output = run_pty(token); assert rc == 0 and token.encode() not in output
    assert (tmp_path/'stdin/token').read_text() == token
    assert token not in pathlib.Path(env['CALL_LOG']).read_text() + (tmp_path/'stdin/env').read_text()
    pathlib.Path(env['CALL_LOG']).unlink()
    for value in ('', 'a b', 'x;y', 'x'*39):
        rc, output = run_pty(value); assert rc and b'does not look like' in output
        assert not pathlib.Path(env['CALL_LOG']).exists()
    rc, output = run_pty('', {'BOOTSTRAP_EUID': '1'}); assert rc and b'run tunnel-token with sudo' in output


def test_no_identifiers_or_open_policy_text():
    readme = (HOST/'README.md').read_text()
    assert readme.index('Access application') < readme.index('route', readme.index('Access application'))
    for path in (HOST/'README.md', HOST/'platform/edge.yaml', HOST/'platform/edge-cloudflared.yaml'):
        text = re.sub(r'sha256:[0-9a-f]{64}', '', path.read_text())
        assert not re.search(r'\b(?:bypass|everyone)\b|[\w.+-]+@[\w.-]+\.[a-z]+|cloudflareaccess\.com|[A-Za-z0-9+/=_-]{40,}', text, re.I)


def test_check_edge_lines(tmp_path):
    env, bindir = shell_env(tmp_path, APPARMOR_PROFILES_FILE=tmp_path/'profiles')
    (tmp_path/'profiles').write_text('stock-demo-default (enforce)\n')
    write_stub(bindir/'tailscale', '''case "$*" in
'ip -4') echo 100.100.1.2;;
'status --json --peers=false') echo '{"Self":{"DNSName":"demo.example-tailnet.ts.net."}}';;
'serve status --json') echo '{"TCP":{"443":{"HTTPS":true}},"Web":{"demo.example-tailnet.ts.net:443":{"Handlers":{"/":{"Proxy":"http://100.100.1.2:30300"}}}}}';;
esac
''')
    write_stub(bindir/'kubectl', '''printf '%s\\n' "$*" >> "$CALL_LOG"
case " $* " in
 *" get secret cloudflared-token "*) case "$MODE" in missing) echo 'Error from server (NotFound)' >&2; exit 1;; error) echo Unauthorized >&2; exit 1;; esac;;
 *"get deployment cloudflared"*".spec.replicas"*) echo "${REPLICAS:-1}";;
 *"get deployment cloudflared"*".status.readyReplicas"*) echo "${READY:-1}";;
 *"get pods -l app=cloudflared"*) printf 'pod/cloudflared\\n'; [[ ${DUP:-0} == 0 ]] || echo pod/second;;
 *"get pods -o name"*) printf 'pod/cloudflared\\n'; [[ ${EXTRA:-0} == 0 ]] || echo pod/extra;;
 *"-n demo-edge"*" exec "*" nslookup "*) [[ ${DNS_FAIL:-0} == 0 ]];;
 *"-n demo-edge"*" exec "*" nc "*) case "$*" in *" 80") [[ ${OPEN80:-0} == 1 ]];; *) [[ ${OPEN443:-0} == 1 ]];; esac;;
 *"-n kgi-collector"*" exec "*" nc "*) exit 1;;
 *"--dry-run=server"*) body=$(cat); case "$body" in *"hostNetwork: true"*|*"hostPort: 80"*|*"hostPath:"*|*"privileged: true"*) exit 1;; esac;;
esac
''')
    for overrides, expected, good in [({'MODE': 'missing'}, 'SKIP: cloudflared (no tunnel token)', True), ({'MODE': 'error'}, 'FAIL: cloudflared single connector ready', False), ({'MODE': 'found'}, 'PASS: cloudflared single connector ready', True), ({'MODE': 'found', 'READY': '0'}, 'FAIL: cloudflared single connector ready', False), ({'MODE': 'found', 'REPLICAS': '2'}, 'FAIL: cloudflared single connector ready', False), ({'MODE': 'found', 'DUP': '1'}, 'FAIL: cloudflared single connector ready', False), ({'MODE': 'found', 'EXTRA': '1'}, 'FAIL: cloudflared single connector ready', False), *[({'MODE': 'missing', key: '1'}, 'FAIL: demo-edge denies other egress', False) for key in ('OPEN80', 'OPEN443', 'DNS_FAIL')]]:
        r = run_bootstrap(tmp_path, 'check_cluster', {**env, **overrides})
        assert expected in r.stdout and (r.returncode == 0) == good, r.stdout + r.stderr
        assert '-n demo-edge delete pod demo-netcheck-demo-edge' in pathlib.Path(env['CALL_LOG']).read_text()
