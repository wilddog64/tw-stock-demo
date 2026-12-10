#!/usr/bin/env bash
set -euo pipefail
set +x

K3S_VERSION='v1.37.3+k3s1'
K3S_SHA256='08ff1663d3e1aa392785c3d8928a33b296ccb6753037e00b490ce35a9810ec3c'
K3S_INSTALL_COMMIT='77c474604bef328a4fd421fd5161c9ab3acedf32'
K3S_INSTALL_SHA256='ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b'
K3S_DATA_DIR=${K3S_DATA_DIR:-/var/lib/rancher/k3s}
BACKUP_DIR=${BACKUP_DIR:-/var/lib/demo-host-backups}
ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ADMIN_KUBECONFIG=${ADMIN_KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}
K3S_BIN_DIR=${K3S_BIN_DIR:-/usr/local/bin}
ETC_DIR=${ETC_DIR:-/etc}
SYSTEMD_DIR=${SYSTEMD_DIR:-/etc/systemd/system}
OS_RELEASE=${OS_RELEASE:-/etc/os-release}
APPARMOR_ENABLED_FILE=${APPARMOR_ENABLED_FILE:-/sys/module/apparmor/parameters/enabled}
APPARMOR_PROFILES_FILE=${APPARMOR_PROFILES_FILE:-/sys/kernel/security/apparmor/profiles}
BOOTSTRAP_EUID=${BOOTSTRAP_EUID:-$EUID}
TEMP_DIRS=("")
CHECK_PODS=("")
K3S_PARTIAL_BACKUP=
K3S_STOPPED_FOR_BACKUP=
cleanup_temp_dirs() {
  local dir entry
  if [[ -n ${K3S_PARTIAL_BACKUP:-} ]]; then rm -rf -- "$K3S_PARTIAL_BACKUP" || printf 'WARN: could not remove partial datastore copy\n' >&2; fi
  if [[ -n ${K3S_STOPPED_FOR_BACKUP:-} ]]; then systemctl start k3s || printf 'WARN: could not restart k3s after datastore copy\n' >&2; fi
  if [[ ${#CHECK_PODS[@]} -gt 1 ]]; then
    for entry in "${CHECK_PODS[@]}"; do
      [[ -z $entry ]] && continue
      kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "${entry%%/*}" delete pod "${entry#*/}" --wait=true >/dev/null 2>&1 || true
    done
  fi
  for dir in "${TEMP_DIRS[@]}"; do [[ -z $dir ]] || rm -rf "$dir"; done
}
trap cleanup_temp_dirs EXIT
register_temp_dir() { TEMP_DIRS+=("$1"); }

fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }

backup_k3s_datastore() {
  local old_umask ts partial item
  for item in server/db server/token server/cred server/tls; do [[ -e "$K3S_DATA_DIR/$item" ]] || fail "missing k3s datastore component: $item"; done
  old_umask=$(umask)
  umask 077
  install -d -m 0700 "$BACKUP_DIR"
  chmod 0700 "$BACKUP_DIR"
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  partial="$BACKUP_DIR/k3s-$ts.partial"
  K3S_PARTIAL_BACKUP=$partial
  systemctl stop k3s
  K3S_STOPPED_FOR_BACKUP=1
  mkdir -m 0700 "$partial"
  cp -a "$K3S_DATA_DIR/server/db" "$K3S_DATA_DIR/server/token" "$K3S_DATA_DIR/server/cred" "$K3S_DATA_DIR/server/tls" "$partial/"
  chmod 0700 "$partial"
  chmod -R go-rwx "$partial"
  chmod 0600 "$partial/token"
  mv -- "$partial" "$BACKUP_DIR/k3s-$ts"
  K3S_PARTIAL_BACKUP=
  systemctl start k3s
  K3S_STOPPED_FOR_BACKUP=
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'k3s-*Z' -print | sort -r | tail -n +4 | while IFS= read -r item; do [[ -z $item ]] || rm -rf -- "$item"; done
  umask "$old_umask"
}

preflight() {
  # shellcheck source=/etc/os-release
  [[ $(. "$OS_RELEASE" && printf '%s' "${ID:-}") == ubuntu ]] || fail 'Ubuntu required'
  [[ $(uname -m) == x86_64 ]] || fail 'x86_64 required'
  [[ $BOOTSTRAP_EUID -eq 0 && -n ${SUDO_USER:-} && $SUDO_USER != root ]] || fail 'run as root through sudo from a non-root user'
  local ips other
  ips=$(tailscale ip -4 2>/dev/null) || fail 'Tailscale IPv4 unavailable'
  [[ $ips =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\. ]] || fail 'Tailscale address is outside 100.64.0.0/10'
  [[ $(printf '%s\n' "$ips" | wc -l | tr -d ' ') == 1 ]] || fail 'expected one Tailscale IPv4 address'
  other=$(ip -o -4 addr show | awk '$4 ~ /^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\./ && $2 != "tailscale0" {n++} END {print n+0}')
  [[ $other == 0 ]] || fail 'another interface has a tailnet-range address'
  local ufw_status
  ufw_status=$(ufw status)
  [[ $ufw_status == *'Status: active'* ]] || fail 'ufw must be active'
  if sudo -n -u "$SUDO_USER" sudo -k -n true >/dev/null 2>&1; then fail 'SUDO_USER must not have passwordless sudo'; fi
  TS_IP=${ips%$'\n'*}
  [[ $TS_IP =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || fail 'invalid tailnet IPv4'
}

edge_secret_status() {
  local result
  if result=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge get secret cloudflared-token -o name 2>&1); then return 0; fi
  [[ $result == *'NotFound'* ]] && return 1
  return 2
}
write_platform() {
  kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f "$ROOT_DIR/deploy/demo-host/platform/namespaces.yaml" -f "$ROOT_DIR/deploy/demo-host/platform/edge.yaml" -f "$ROOT_DIR/deploy/demo-host/platform/kgi-collector-netpol.yaml" -f "$ROOT_DIR/deploy/demo-host/platform/deployer-rbac.yaml"
  local status=0
  edge_secret_status || status=$?
  case $status in
    0) kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge apply -f "$ROOT_DIR/deploy/demo-host/platform/edge-cloudflared.yaml"
       kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge rollout status deployment/cloudflared --timeout=120s ;;
    1) : ;;
    *) fail 'cannot read cloudflared token Secret' ;;
  esac
}
tunnel_token() {
  local token
  [[ -t 0 ]] || fail 'tunnel-token needs a terminal'
  IFS= read -rs -p 'Cloudflare tunnel token: ' token || token=
  printf '\n' >&2
  if [[ ! $token =~ ^[A-Za-z0-9+/=_-]{40,}$ ]]; then unset token; fail 'that does not look like a tunnel token'; fi
  printf '%s' "$token" | kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge create secret generic cloudflared-token --from-file=token=/dev/stdin --dry-run=client -o yaml | kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f - >/dev/null
  unset token
  kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge apply -f "$ROOT_DIR/deploy/demo-host/platform/edge-cloudflared.yaml"
  kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge rollout restart deployment/cloudflared
  kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge rollout status deployment/cloudflared --timeout=120s
}

secret_dir() { umask 077; SECRET_DIR=$(mktemp -d); register_temp_dir "$SECRET_DIR"; }
apply_secret_key() {
  local name=$1 key=$2 value=$3
  printf '%s' "$value" | kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo create secret generic "$name" --from-file="$key=/dev/stdin" --dry-run=client -o yaml | kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f - >/dev/null
}
ensure_pg_secret() {
  local pg grafana
  if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo get secret stock-demo-pg >/dev/null 2>&1; then
    pg=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo get secret stock-demo-pg -o 'jsonpath={.data.password}' | base64 -d)
    grafana=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo get secret stock-demo-pg -o 'jsonpath={.data.grafana_password}' | base64 -d)
  else
    pg=$(openssl rand -hex 24); grafana=$(openssl rand -hex 24)
    printf '%s' "$pg" > "$SECRET_DIR/password"
    printf '%s' "$grafana" > "$SECRET_DIR/grafana_password"
    printf '%s' "$pg" | kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo create secret generic stock-demo-pg --from-file=password=/dev/stdin --dry-run=client -o yaml > "$SECRET_DIR/stock-demo-pg-password.yaml"
    printf '%s' "$grafana" | kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo create secret generic stock-demo-pg --from-file=grafana_password=/dev/stdin --dry-run=client -o yaml > "$SECRET_DIR/stock-demo-pg-grafana.yaml"
    {
      cat <<EOF_PG_SECRET
apiVersion: v1
kind: Secret
metadata:
  name: stock-demo-pg
  namespace: stock-demo
type: Opaque
data:
EOF_PG_SECRET
      awk '$1 == "data:" {in_data=1; next} in_data && /^[^ ]/ {exit} in_data {print}' "$SECRET_DIR/stock-demo-pg-password.yaml"
      awk '$1 == "data:" {in_data=1; next} in_data && /^[^ ]/ {exit} in_data {print}' "$SECRET_DIR/stock-demo-pg-grafana.yaml"
    } > "$SECRET_DIR/stock-demo-pg.yaml"
    kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f - < "$SECRET_DIR/stock-demo-pg.yaml" >/dev/null
  fi
  printf '%s' "$grafana" > "$SECRET_DIR/grafana_password"
  cat > "$SECRET_DIR/tw-stock-demo-datasource.yaml" <<EOF_DS
apiVersion: 1
datasources:
  - name: TW Stock (Postgres)
    uid: tw-stock-pg
    type: grafana-postgresql-datasource
    url: stock-demo-pg.stock-demo.svc:5432
    user: grafana_ro
    editable: false
    jsonData: {database: stockdemo, sslmode: disable, postgresVersion: 1700, maxOpenConns: 4, maxIdleConns: 2}
    secureJsonData: {password: "$grafana"}
EOF_DS
  kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo create secret generic tw-stock-demo-grafana-datasource --from-file=tw-stock-demo-datasource.yaml=/dev/stdin --dry-run=client -o yaml < "$SECRET_DIR/tw-stock-demo-datasource.yaml" | kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f - >/dev/null
  if ! kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo get secret grafana-admin >/dev/null 2>&1; then
    local first second
    read -rs -p 'Grafana admin password: ' first; printf '\n' >&2
    read -rs -p 'Confirm Grafana admin password: ' second; printf '\n' >&2
    [[ -n $first && $first == "$second" ]] || fail 'passwords empty or do not match'
    apply_secret_key grafana-admin admin-password "$first"
  fi
}
write_deployer_kubeconfig() {
  local home token ca dir tmp
  home=$(getent passwd "$SUDO_USER" | cut -d: -f6)
  [[ -n $home && -d $home ]] || fail 'could not find deployer home'
  dir="$home/.kube"; install -d -m 0700 -o "$SUDO_USER" -g "$(id -gn "$SUDO_USER")" "$dir"
  token=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" create token deployer -n stock-demo --duration=720h)
  ca=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" config view --raw -o 'jsonpath={.clusters[0].cluster.certificate-authority-data}')
  tmp=$(mktemp "$dir/config.XXXXXX")
  umask 077
  cat > "$tmp" <<EOF_KCFG
apiVersion: v1
kind: Config
clusters:
- name: k3s
  cluster:
    certificate-authority-data: $ca
    server: https://127.0.0.1:6443
contexts:
- name: deployer@k3s
  context:
    cluster: k3s
    namespace: stock-demo
    user: deployer
current-context: deployer@k3s
users:
- name: deployer
  user:
    token: $token
EOF_KCFG
  chown "$SUDO_USER:$(id -gn "$SUDO_USER")" "$tmp"
  chmod 0600 "$tmp"
  mv -f "$tmp" "$dir/config"
  date -u -d '+30 days' '+Deployer token expires approximately %Y-%m-%d UTC'
}
install_k3s() {
  local current work tsconfig
  if current=$(k3s --version 2>/dev/null); then
    [[ $current == *"$K3S_VERSION"* ]] || fail 'another k3s version is already installed'
    if [[ -d "$K3S_DATA_DIR/server/db" ]]; then backup_k3s_datastore; fi
    return
  fi
  if [[ -d "$K3S_DATA_DIR/server/db" ]]; then backup_k3s_datastore; fi
  work=$(mktemp -d)
  register_temp_dir "$work"
  curl -fsSLo "$work/k3s" "https://github.com/k3s-io/k3s/releases/download/$K3S_VERSION/k3s"
  curl -fsSLo "$work/install.sh" "https://raw.githubusercontent.com/k3s-io/k3s/$K3S_INSTALL_COMMIT/install.sh"
  printf '%s  %s\n' "$K3S_SHA256" "$work/k3s" | sha256sum -c - >/dev/null || fail 'k3s binary hash mismatch'
  printf '%s  %s\n' "$K3S_INSTALL_SHA256" "$work/install.sh" | sha256sum -c - >/dev/null || fail 'installer hash mismatch'
  install -m 0755 "$work/k3s" "$K3S_BIN_DIR/k3s"
  install -d -m 0755 "$ETC_DIR/rancher/k3s"
  tsconfig=$(sed "s/TS_IP/$TS_IP/g" "$ROOT_DIR/deploy/demo-host/k3s-config.yaml")
  printf '%s\n' "$tsconfig" > "$ETC_DIR/rancher/k3s/config.yaml"
  chmod 0600 "$ETC_DIR/rancher/k3s/config.yaml"
  install -d -m 0755 "$SYSTEMD_DIR/k3s.service.d"
  install -m 0644 "$ROOT_DIR/deploy/demo-host/k3s-after-tailscale.conf" "$SYSTEMD_DIR/k3s.service.d/10-after-tailscale.conf"
  INSTALL_K3S_SKIP_DOWNLOAD=true INSTALL_K3S_VERSION="$K3S_VERSION" sh "$work/install.sh"
  systemctl daemon-reload
  systemctl restart k3s
}
install_apparmor_profile() {
  [[ -f $APPARMOR_ENABLED_FILE && $(cat "$APPARMOR_ENABLED_FILE") == Y ]] || fail 'AppArmor is not enabled'
  command -v apparmor_parser >/dev/null 2>&1 || fail 'apparmor_parser is required'
  apparmor_parser -Q -K "$ROOT_DIR/deploy/demo-host/apparmor/stock-demo-default" || fail 'AppArmor profile compile failed'
  install -d -m 0755 "$ETC_DIR/apparmor.d"
  install -m 0644 "$ROOT_DIR/deploy/demo-host/apparmor/stock-demo-default" "$ETC_DIR/apparmor.d/stock-demo-default"
  apparmor_parser -r "$ETC_DIR/apparmor.d/stock-demo-default" || fail 'AppArmor profile load failed'
  grep -Fxq 'stock-demo-default (enforce)' "$APPARMOR_PROFILES_FILE" || fail 'AppArmor profile not loaded in enforce mode'
}
tailnet_name() {
  local status
  status=$(tailscale status --json --peers=false) || return 1
  printf '%s' "$status" | python3 -c 'from json import load
from sys import stdin
from re import fullmatch
try:
    name = load(stdin)["Self"]["DNSName"]
    name = name[:-1] if name[-1:] == "." else name
    if not fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?\.[a-z0-9]([a-z0-9-]*[a-z0-9])?\.ts\.net", name): raise ValueError()
    print(name)
except (ValueError, KeyError, TypeError):
    exit(1)' || return 1
}
serve_config_ok() {
  local config
  config=$(tailscale serve status --json) || return 1
  printf '%s' "$config" | python3 -c 'from json import load
from sys import stdin, argv
try:
    c = load(stdin)
    assert c["TCP"] == {"443": {"HTTPS": True}} and c["TCP"]["443"]["HTTPS"] is True
    assert c["Web"] == {argv[1] + ":443": {"Handlers": {"/": {"Proxy": "http://" + argv[2] + ":30300"}}}}
    assert isinstance(c["AllowFunnel"], dict) and all(c["AllowFunnel"][k] is False for k in c["AllowFunnel"]) if "AllowFunnel" in c else True
    assert not c["Foreground"] if "Foreground" in c else True
    assert not c["Services"] if "Services" in c else True
    assert not any(c[k] for k in c if k not in ("TCP", "Web", "AllowFunnel", "Foreground", "Services"))
except (ValueError, KeyError, TypeError, AssertionError, AttributeError):
    exit(1)' "$1" "$2"
}
install_tailscale_serve() {
  local name status domains attempt
  command -v python3 >/dev/null || fail 'python3 is required'
  command -v timeout >/dev/null || fail 'timeout is required'
  command -v curl >/dev/null || fail 'curl is required'
  name=$(tailnet_name) || fail 'cannot read the tailnet name'
  status=$(tailscale status --json --peers=false) || fail 'HTTPS certificates are not enabled for this tailnet (admin console: DNS, HTTPS Certificates)'
  domains=$(printf '%s' "$status" | python3 -c 'from json import load
from sys import stdin
try:
    print("\n".join(load(stdin)["CertDomains"] or []))
except (ValueError, KeyError, TypeError):
    exit(1)') || fail 'HTTPS certificates are not enabled for this tailnet (admin console: DNS, HTTPS Certificates)'
  grep -Fxq -- "$name" <<< "$domains" || fail 'HTTPS certificates are not enabled for this tailnet (admin console: DNS, HTTPS Certificates)'
  timeout 60 tailscale serve --bg --https=443 "http://$TS_IP:30300" </dev/null || fail 'tailscale serve failed or timed out'
  serve_config_ok "$name" "$TS_IP" || fail 'tailscale serve config is not the expected tailnet-only HTTPS proxy'
  for attempt in 1 2 3; do
    if curl -sS --max-time 60 --resolve "$name:443:$TS_IP" -o /dev/null "https://$name/"; then return 0; fi
    if [[ $attempt != 3 ]]; then sleep 10 || fail 'certificate warm-up delay failed'; fi
  done
  fail 'tailnet HTTPS certificate not ready'
}
install_host() {
  preflight
  install_apparmor_profile
  install_k3s
  ufw allow in on cni0
  local elapsed=0
  until kubectl --kubeconfig "$ADMIN_KUBECONFIG" get nodes >/dev/null 2>&1; do
    if (( elapsed >= 180 )); then fail 'k3s API did not become ready within 180 seconds'; fi
    sleep 2
    elapsed=$((elapsed + 2))
  done
  write_platform
  secret_dir
  ensure_pg_secret
  write_deployer_kubeconfig
  install_tailscale_serve
}
renew_token() { preflight; write_deployer_kubeconfig; }
check_cluster() {
  local tmp ns pod manifest ready
  local failures=0
  tmp=$(mktemp -d); register_temp_dir "$tmp"
  if grep -Fxq 'stock-demo-default (enforce)' "$APPARMOR_PROFILES_FILE" 2>/dev/null; then
    printf '%s\n' 'PASS: AppArmor profile stock-demo-default loaded'
  else
    printf '%s\n' 'FAIL: AppArmor profile stock-demo-default loaded'; failures=$((failures + 1))
  fi
  local ip name
  if ip=$(tailscale ip -4) && [[ -n $ip ]] && name=$(tailnet_name) && serve_config_ok "$name" "$ip"; then
    printf '%s\n' 'PASS: Tailscale Serve is the tailnet-only HTTPS proxy (Funnel off)'
  else
    printf '%s\n' 'FAIL: Tailscale Serve is the tailnet-only HTTPS proxy (Funnel off)'; failures=$((failures + 1))
  fi
  local edge_status=0 replicas ready_replicas pods all_pods
  edge_secret_status || edge_status=$?
  if [[ $edge_status -eq 1 ]]; then
    printf '%s\n' 'SKIP: cloudflared (no tunnel token)'
  elif [[ $edge_status -eq 0 ]] && replicas=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge get deployment cloudflared -o 'jsonpath={.spec.replicas}') && ready_replicas=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge get deployment cloudflared -o 'jsonpath={.status.readyReplicas}') && pods=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge get pods -l app=cloudflared -o name) && all_pods=$(kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n demo-edge get pods -o name) && [[ $replicas == 1 && $ready_replicas == 1 && $(printf '%s\n' "$pods" | grep -c '^pod/' || true) == 1 && $(printf '%s\n' "$all_pods" | grep -c '^pod/' || true) == 1 ]]; then
    printf '%s\n' 'PASS: cloudflared single connector ready'
  else
    printf '%s\n' 'FAIL: cloudflared single connector ready'; failures=$((failures + 1))
  fi
  for ns in kgi-collector stock-demo demo-edge; do
    pod="demo-netcheck-$ns"
    CHECK_PODS+=("$ns/$pod")
    manifest="$tmp/$pod.yaml"
    cat > "$manifest" <<EOF_CHECK_POD
apiVersion: v1
kind: Pod
metadata:
  name: $pod
  namespace: $ns
spec:
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: $([[ $ns == demo-edge ]] && echo 65532 || echo 65534)
$([[ $ns == demo-edge ]] && echo "    runAsGroup: 65532" && echo "    fsGroup: 65532")
    seccompProfile: {type: RuntimeDefault}
$([[ $ns != kgi-collector ]] && echo "    appArmorProfile: {type: Localhost, localhostProfile: stock-demo-default}")
  containers:
    - name: probe
      image: busybox:1.36.1@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
      command: ["sh", "-c", "sleep 300"]
      securityContext:
        allowPrivilegeEscalation: false
$([[ $ns == demo-edge ]] && echo "        readOnlyRootFilesystem: true")
        capabilities: {drop: [ALL]}
EOF_CHECK_POD
    if kubectl --kubeconfig "$ADMIN_KUBECONFIG" apply -f "$manifest" >/dev/null 2>&1 && kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" wait --for=condition=Ready "pod/$pod" --timeout=120s >/dev/null 2>&1; then
      ready=yes
    else
      ready=no
    fi
    if [[ $ready != yes ]]; then
      if [[ $ns == demo-edge ]]; then printf '%s\n' 'FAIL: demo-edge denies other egress'; else printf 'FAIL: %s probe pod not ready\n' "$ns"; fi
      failures=$((failures + 1))
      kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" delete pod "$pod" --wait=true >/dev/null 2>&1 || true
      continue
    fi
    if [[ $ns == demo-edge ]]; then
      if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nslookup kubernetes.default.svc.cluster.local >/dev/null 2>&1 && ! kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nc -z -w 5 1.1.1.1 80 >/dev/null 2>&1 && ! kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nc -z -w 5 1.1.1.1 443 >/dev/null 2>&1; then
        printf '%s\n' 'PASS: demo-edge denies other egress'
      else
        printf '%s\n' 'FAIL: demo-edge denies other egress'; failures=$((failures + 1))
      fi
      kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" delete pod "$pod" --wait=true >/dev/null 2>&1 || true
      continue
    fi
    if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nslookup kubernetes.default.svc.cluster.local >/dev/null 2>&1; then
      printf 'PASS: %s DNS\n' "$ns"
    else
      printf 'FAIL: %s DNS\n' "$ns"; failures=$((failures + 1))
    fi
    if [[ $ns == stock-demo ]]; then
      if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- sh -c 'sleep 60 & p=$!; kill -TERM "$p" || { kill -9 "$p" 2>/dev/null; exit 1; }; wait "$p"; [ $? -eq 143 ]' >/dev/null 2>&1; then
        printf '%s\n' 'PASS: stock-demo in-container signal'
      else
        printf '%s\n' 'FAIL: stock-demo in-container signal'; failures=$((failures + 1))
      fi
    fi
    if [[ $ns == kgi-collector ]]; then
      if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nc -z -w 5 1.1.1.1 443 >/dev/null 2>&1; then
        printf '%s\n' 'FAIL: kgi-collector egress open'; failures=$((failures + 1))
      else
        printf '%s\n' 'PASS: kgi-collector egress blocked'
      fi
    else
      if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" exec "$pod" -- nc -z -w 5 1.1.1.1 443 >/dev/null 2>&1; then
        printf '%s\n' 'PASS: stock-demo egress works (control)'
      else
        printf '%s\n' 'FAIL: stock-demo egress unavailable (control)'; failures=$((failures + 1))
      fi
    fi
    kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n "$ns" delete pod "$pod" --wait=true >/dev/null 2>&1 || true
  done
  for mode in privileged hostPath hostNetwork hostPort; do
    if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo apply --dry-run=server -f - >/dev/null 2>&1 <<EOF_POD
apiVersion: v1
kind: Pod
metadata: {name: demo-security-check}
spec:
  hostNetwork: $([[ $mode == hostNetwork ]] && echo true || echo false)
  containers:
  - name: check
    image: busybox:1.36.1@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
    command: [sleep, "1"]
    securityContext:
      privileged: $([[ $mode == privileged ]] && echo true || echo false)
      $([[ $mode == hostPath ]] && echo 'allowPrivilegeEscalation: true' || echo 'allowPrivilegeEscalation: false')
      $([[ $mode == hostPath ]] && echo 'capabilities: {add: [SYS_ADMIN]}' || echo 'capabilities: {drop: [ALL]}')
    $([[ $mode == hostPort ]] && echo 'ports: [{containerPort: 80, hostPort: 80}]' || echo 'ports: []')
  $([[ $mode == hostPath ]] && echo 'volumes: [{name: h, hostPath: {path: /}}]' || echo 'volumes: []')
EOF_POD
    then printf 'FAIL: stock-demo allowed %s\n' "$mode"; failures=$((failures + 1)); else printf 'PASS: stock-demo denied %s\n' "$mode"; fi
  done
  if kubectl --kubeconfig "$ADMIN_KUBECONFIG" -n stock-demo apply --dry-run=server -f - >/dev/null 2>&1 <<'EOF_PLAIN_POD'
apiVersion: v1
kind: Pod
metadata: {name: demo-plain-control}
spec:
  containers:
    - name: check
      image: busybox:1.36.1@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
      command: [sleep, "1"]
      securityContext:
        runAsNonRoot: true
        runAsUser: 65534
        allowPrivilegeEscalation: false
        capabilities: {drop: [ALL]}
        seccompProfile: {type: RuntimeDefault}
EOF_PLAIN_POD
  then printf '%s\n' 'PASS: stock-demo accepts a plain pod (control)'
  else printf '%s\n' 'FAIL: stock-demo rejects a plain pod (control)'; failures=$((failures + 1)); fi
  [[ $failures -eq 0 ]]
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  case ${1:-} in
    install) install_host ;;
    renew-token) preflight; write_deployer_kubeconfig ;;
    tunnel-token) [[ $BOOTSTRAP_EUID -eq 0 ]] || fail 'run tunnel-token with sudo'; tunnel_token ;;
    check) [[ $BOOTSTRAP_EUID -eq 0 ]] || fail 'run check with sudo'; check_cluster ;;
    *) fail 'usage: bootstrap.sh {install|renew-token|tunnel-token|check}' ;;
  esac
fi
