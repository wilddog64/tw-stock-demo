#!/usr/bin/env bash
set -euo pipefail
set +x

usage() { echo 'usage: bash deploy/demo-host/install-remote.sh <ssh-host> <40-hex-ref> [--skip-install] [--drills]' >&2; }
fail_usage() { usage; exit 2; }
quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
valid_path() {
  local part rest=$1
  [[ $rest != /* && $rest != */ && $rest =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || return 1
  while [[ $rest == */* ]]; do part=${rest%%/*}; [[ $part == . || $part == .. ]] && return 1; rest=${rest#*/}; done
  [[ $rest != . && $rest != .. ]]
}

[[ $# -ge 2 ]] || fail_usage
host=$1 ref=$2; shift 2
host_re='^[A-Za-z0-9][A-Za-z0-9._-]*$'
ref_re='^[0-9a-f]{40}$'
url_re='^https://[A-Za-z0-9][A-Za-z0-9._/:-]*$'
local_url_re='^/[A-Za-z0-9._/-]+$'
addr_re='^[A-Za-z0-9][A-Za-z0-9.:-]*$'
[[ $host =~ $host_re && $ref =~ $ref_re ]] || fail_usage
dir=${DEMO_HOST_DIR:-tw-stock-demo}
repo=${DEMO_HOST_REPO_URL:-https://github.com/wilddog64/tw-stock-demo.git}
[[ $dir =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] && valid_path "$dir" || fail_usage
[[ $repo =~ $url_re || $repo =~ $local_url_re ]] || fail_usage
if [[ -n ${PUBLIC_ADDR:-} ]]; then
  [[ $PUBLIC_ADDR =~ $addr_re && -n ${PROBE_CONTROL_ADDR:-} && $PROBE_CONTROL_ADDR =~ $addr_re ]] || fail_usage
elif [[ -n ${PROBE_CONTROL_ADDR:-} ]]; then fail_usage
fi
skip_install=0 drills=0
for arg in "$@"; do case $arg in --skip-install) [[ $skip_install == 0 ]] || fail_usage; skip_install=1;; --drills) [[ $drills == 0 ]] || fail_usage; drills=1;; *) fail_usage;; esac; done
if [[ $skip_install == 0 && ! -t 0 && ${DEMO_HOST_ASSUME_TTY:-} != 1 ]]; then echo 'install requires a terminal' >&2; exit 2; fi

qref=$(quote "$ref") qdir=$(quote "$dir")
base="cd -- $qdir && export KUBECONFIG=\"\$HOME/.kube/config\""
status_ref="current: $ref"
declare -a names=(checkout install deploy status drills public-probe)
declare -a rows=( 'NOT RUN (earlier phase failed)' 'NOT RUN (earlier phase failed)' 'NOT RUN (earlier phase failed)' 'NOT RUN (earlier phase failed)' 'NOT RUN (earlier phase failed)' 'NOT RUN (earlier phase failed)' )
failed=0
record() { local i=$1 rc=$2; if (( rc == 0 )); then rows[$i]=PASS; elif (( rc == 255 )); then rows[$i]='FAIL (ssh)'; failed=1; else rows[$i]="FAIL (rc $rc)"; failed=1; fi; }
remote() { ssh -o ServerAliveInterval=30 -- "$host" "$@"; }
run_checkout() {
  remote bash -s -- "$(quote "$ref")" "$(quote "$repo")" "$(quote "$dir")" <<'REMOTE'
set -eu
ref=$1 url=$2 dir=$3
GIT=(git -c core\.hooksPath=/dev/null -c core\.fsmonitor=false -c submodule\.recurse=false -c protocol\.file\.allow=always)
if [ -L "$dir" ] || [ -L "$dir/.git" ]; then echo 'refusing symlinked checkout' >&2; exit 1; fi
if [ ! -e "$dir" ]; then "${GIT[@]}" clone -- "$url" "$dir"; fi
cd -- "$dir"
[ "$("${GIT[@]}" remote get-url origin)" = "$url" ] || { echo 'refusing foreign origin' >&2; exit 1; }
[ "$("${GIT[@]}" rev-parse --show-toplevel)" = "$(pwd -P)" ] || { echo 'refusing nested checkout' >&2; exit 1; }
[ -z "$("${GIT[@]}" status --porcelain)" ] || { echo 'refusing dirty checkout' >&2; exit 1; }
"${GIT[@]}" fetch --prune origin
"${GIT[@]}" cat-file -e "$ref^{commit}"
"${GIT[@]}" checkout --detach "$ref"
[ "$("${GIT[@]}" rev-parse HEAD)" = "$ref" ]
[ -z "$("${GIT[@]}" status --porcelain)" ]
REMOTE
}
phase() { printf '== phase %s: %s\n' "$1" "$2"; }

phase 1 checkout
if run_checkout; then rows[0]=PASS; else rc=$?; record 0 "$rc"; fi
if [[ ${rows[0]} == PASS ]]; then
  if (( skip_install )); then rows[1]='SKIP (--skip-install)';
  else
    phase 2 install
    install_cmd="git_safe() { git -c core\\.hooksPath=/dev/null -c core\\.fsmonitor=false -c submodule\\.recurse=false -c protocol\\.file\\.allow=always \"\$@\"; }; cd -- $qdir && [ ! -L . ] && [ \"\$(git_safe rev-parse --show-toplevel)\" = \"\$(pwd -P)\" ] && [ \"\$(git_safe rev-parse HEAD)\" = $qref ] && [ -z \"\$(git_safe status --porcelain)\" ] && sudo bash deploy/demo-host/bootstrap.sh install && sudo bash deploy/demo-host/bootstrap.sh check"
    if ssh -t -o ServerAliveInterval=30 -- "$host" "$install_cmd"; then rows[1]=PASS; else rc=$?; record 1 "$rc"; fi
  fi
fi
if [[ ${rows[0]} == PASS && ( ${rows[1]} == PASS || ${rows[1]} == 'SKIP (--skip-install)' ) ]]; then
  phase 3 deploy
  if remote "$base && bash deploy/demo-host/deploy.sh deploy"; then rows[2]=PASS; else rc=$?; record 2 "$rc"; fi
  if [[ ${rows[2]} == PASS ]]; then
    if output=$(remote "$base && bash deploy/demo-host/deploy.sh status"); then
      if grep -Fxq "$status_ref" <<< "$output"; then rows[3]=PASS; else rows[3]='FAIL (rc 1)'; failed=1; fi
    else rc=$?; record 3 "$rc"; fi
  fi
  if [[ ${rows[3]} == PASS ]]; then
    if remote "$base && bash deploy/demo-host/deploy.sh browser-check"; then :; else rc=$?; record 3 "$rc"; fi
  fi
fi
if [[ ${rows[3]} == PASS ]]; then
  if (( drills )); then
    phase 4 drills
    if remote "$base && bash deploy/demo-host/deploy.sh backup-now"; then
      if backup_output=$(remote "$base && bash deploy/demo-host/deploy.sh backups"); then
        dump_re='(^|[[:space:]])/backups/(stockdemo-[0-9]{8}T[0-9]{6}Z\.dump)$'
        dump=
        while IFS= read -r line; do if [[ $line =~ $dump_re ]]; then candidate=${BASH_REMATCH[2]}; [[ $candidate =~ ^stockdemo-[0-9]{8}T[0-9]{6}Z\.dump$ ]] && { dump=$candidate; break; }; fi; done <<< "$backup_output"
        if [[ -n $dump ]]; then
          qdump=$(quote "$dump")
          if remote "$base && env -u DEMO_HOST_CONFIRM_RESTORE bash deploy/demo-host/deploy.sh restore $qdump"; then rows[4]=PASS; else rc=$?; record 4 "$rc"; fi
        else rows[4]='FAIL (rc 1)'; failed=1; fi
      else rc=$?; record 4 "$rc"; fi
    else rc=$?; record 4 "$rc"; fi
  else rows[4]='SKIP (--drills not set)'; fi
fi
if [[ ${rows[3]} == PASS && ( ${rows[4]} == PASS || ${rows[4]} == 'SKIP (--drills not set)' ) ]]; then
  if [[ -z ${PUBLIC_ADDR:-} ]]; then rows[5]='SKIP (PUBLIC_ADDR not set)';
  else
    phase 5 public-probe
    nc_bin=${NC_BIN:-/usr/bin/nc}
    if [[ ! $nc_bin =~ ^/[A-Za-z0-9._/-]+$ || ! -x $nc_bin ]]; then rows[5]='FAIL (rc 1)'; failed=1
    else
      resolved=0
      lookup=$(dscacheutil -q host -a name "$PUBLIC_ADDR" 2>/dev/null || true)
      if grep -q 'ip_address:' <<< "$lookup"; then resolved=1
      elif command -v host >/dev/null 2>&1 && host "$PUBLIC_ADDR" >/dev/null 2>&1; then resolved=1; fi
      if (( ! resolved )) || ! "$nc_bin" -z -G 3 -w 3 "$PROBE_CONTROL_ADDR" 30300; then rows[5]='FAIL (rc 1)'; failed=1
      else
        probe_failed=0
        for port in 22 80 443 3000 5432 6443 10250 30300; do
          if "$nc_bin" -z -G 3 -w 3 "$PUBLIC_ADDR" "$port"; then probe_failed=1; break
          else rc=$?; [[ $rc == 1 ]] || { probe_failed=1; break; }; fi
        done
        if (( probe_failed )); then rows[5]='FAIL (rc 1)'; failed=1; else rows[5]=PASS; fi
      fi
    fi
  fi
fi
printf '\nSummary (ref %s):\n' "$ref"
for i in 0 1 2 3 4 5; do printf '%s: %s\n' "${names[$i]}" "${rows[$i]}"; [[ ${rows[$i]} != 'NOT RUN (earlier phase failed)' ]] || failed=1; done
exit "$failed"
