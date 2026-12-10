#!/usr/bin/env bash
set -euo pipefail
set +x
ROOT_DIR=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
RECORD=demo-host-deploys
TMP_WORKTREE=
record_current=
record_previous=
record_attempt=
record_history=
restore_patch=0
restore_status=0
daily_patch=0
backup_patch=0

usage() { echo 'usage: deploy.sh [deploy|rollback|status|browser-check|backup-now|backups|restore <dump> [--to stockdemo_restore_check|--to stockdemo]]' >&2; }
read_record() {
  local err rc
  err=$(mktemp)
  if kubectl -n stock-demo get configmap "$RECORD" -o name >/dev/null 2>"$err"; then
    record_current=$(kubectl -n stock-demo get configmap "$RECORD" -o 'jsonpath={.data.current}')
    record_previous=$(kubectl -n stock-demo get configmap "$RECORD" -o 'jsonpath={.data.previous}')
    record_attempt=$(kubectl -n stock-demo get configmap "$RECORD" -o 'jsonpath={.data.attempt}')
    record_history=$(kubectl -n stock-demo get configmap "$RECORD" -o 'jsonpath={.data.history}')
    rm -f "$err"
  else
    rc=$?
    if grep -q NotFound "$err"; then record_current=; record_previous=; record_attempt=; record_history=; rm -f "$err"; else cat "$err" >&2; rm -f "$err"; return "$rc"; fi
  fi
}
write_record() {
  kubectl -n stock-demo create configmap "$RECORD" --from-literal=current="$record_current" --from-literal=previous="$record_previous" --from-literal=attempt="$record_attempt" --from-literal=history="$record_history" --dry-run=client -o yaml | kubectl -n stock-demo label --local -f - demo-host/record=true -o yaml | kubectl -n stock-demo apply -f - >/dev/null
}
add_history() {
  local sha=$1 verb=$2 now
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  record_history="$now $sha $verb${record_history:+$'\n'$record_history}"
  record_history=$(printf '%s\n' "$record_history" | head -n 20)
}
render() { kubectl -n stock-demo kustomize --load-restrictor LoadRestrictionsNone "$1"; }
apply_deploy() {
  kubectl -n stock-demo delete job stock-demo-backfill --ignore-not-found --wait=true
  render "$ROOT_DIR/deploy/demo-host/app" | kubectl -n stock-demo apply -f - -l 'demo-host/phase!=backfill'
  kubectl -n stock-demo rollout status statefulset/stock-demo-pg --timeout=300s
  kubectl -n stock-demo rollout status deployment/grafana --timeout=300s
  render "$ROOT_DIR/deploy/demo-host/app" | kubectl -n stock-demo apply -f - -l 'demo-host/phase=backfill'
  if ! kubectl -n stock-demo wait --for=condition=complete job/stock-demo-backfill --timeout=1800s; then kubectl -n stock-demo logs job/stock-demo-backfill; return 1; fi
}
run_deploy() {
  [[ -z $(git -C "$ROOT_DIR" status --porcelain) ]] || { echo 'FAIL: working tree is not clean' >&2; return 1; }
  read_record
  local head old_current
  head=$(git -C "$ROOT_DIR" rev-parse HEAD); old_current=$record_current
  record_attempt=$head; write_record
  apply_deploy
  kubectl -n stock-demo rollout restart deployment/grafana
  kubectl -n stock-demo rollout status deployment/grafana --timeout=300s
  record_attempt=
  if [[ $head != "$old_current" ]]; then record_previous=$old_current; record_current=$head; fi
  add_history "$head" deploy
  write_record
}
cleanup_worktree() {
  if [[ -n ${TMP_WORKTREE:-} ]]; then git -C "$ROOT_DIR" worktree remove --force -- "$TMP_WORKTREE" || true; rm -rf -- "$TMP_WORKTREE"; fi
}
run_rollback() {
  read_record
  local target reason start
  if [[ -n $record_attempt && $record_attempt != "$record_current" ]]; then target=$record_current; reason='failed deploy'; else target=$record_previous; reason=previous; fi
  printf 'rollback target %s (%s)\n' "$target" "$reason"
  [[ $target =~ ^[0-9a-fA-F]{40}$ ]] && git -C "$ROOT_DIR" cat-file -e -- "$target^{commit}" || { echo 'FAIL: invalid rollback target' >&2; return 1; }
  start=$(date +%s); TMP_WORKTREE=$(mktemp -d); rmdir "$TMP_WORKTREE"; trap cleanup_worktree EXIT
  git -C "$ROOT_DIR" worktree add --detach -- "$TMP_WORKTREE" "$target"
  render "$TMP_WORKTREE/deploy/demo-host/app" >/dev/null
  kubectl -n stock-demo delete job stock-demo-backfill --ignore-not-found --wait=true
  render "$TMP_WORKTREE/deploy/demo-host/app" | kubectl -n stock-demo apply -f - -l 'demo-host/phase!=backfill'
  kubectl -n stock-demo rollout status statefulset/stock-demo-pg --timeout=300s
  kubectl -n stock-demo rollout status deployment/grafana --timeout=300s
  kubectl -n stock-demo rollout restart deployment/grafana
  kubectl -n stock-demo rollout status deployment/grafana --timeout=300s
  if [[ $reason == previous ]]; then local old=$record_current; record_current=$target; record_previous=$old; fi
  record_attempt=; add_history "$target" rollback; write_record
  printf 'elapsed seconds: %s\n' "$(( $(date +%s) - start ))"
  cleanup_worktree; trap - EXIT
}
run_status() {
  read_record
  printf 'current: %s\nprevious: %s\nattempt: %s\nhistory:\n%s\n' "$record_current" "$record_previous" "$record_attempt" "$record_history"
}
job_terminal() { local conditions; conditions=$(kubectl -n stock-demo get job "$1" -o 'jsonpath={.status.conditions[?(@.type=="Complete")].status}{.status.conditions[?(@.type=="Failed")].status}' 2>/dev/null) || return 1; [[ $conditions == *True* ]]; }
wait_job_terminal() {
  local job=$1 timeout=$2 elapsed=0
  while (( elapsed < timeout )); do
    if job_terminal "$job"; then return 0; fi
    sleep 2
    elapsed=$((elapsed + 2))
  done
  return 1
}
run_backup_now() {
  local jobs name
  jobs=$(kubectl -n stock-demo get jobs -l app=stock-demo-pg-backup -o 'jsonpath={range .items[*]}{.metadata.name}{" "}{.status.conditions[?(@.type=="Complete")].status}{" "}{.status.conditions[?(@.type=="Failed")].status}{"\n"}{end}')
  while read -r name complete failed; do [[ -z $name || $complete == True || $failed == True ]] || { echo 'FAIL: backup Job already active' >&2; return 1; }; done <<< "$jobs"
  name="stock-demo-pg-backup-manual-$(date -u +%Y%m%d%H%M%S)"
  kubectl -n stock-demo create job "$name" --from=cronjob/stock-demo-pg-backup
  if ! wait_job_terminal "$name" 600; then kubectl -n stock-demo logs "job/$name" || true; kubectl -n stock-demo delete job "$name" --wait=true; return 1; fi
  kubectl -n stock-demo logs "job/$name"
  local completed; completed=$(kubectl -n stock-demo get job "$name" -o 'jsonpath={.status.conditions[?(@.type=="Complete")].status}') || return 1
  [[ $completed == True ]] || return 1
  local manual; manual=$(kubectl -n stock-demo get jobs -l app=stock-demo-pg-backup -o 'jsonpath={range .items[*]}{.metadata.name}{"\n"}{end}' | grep '^stock-demo-pg-backup-manual-' | sort -r)
  printf '%s\n' "$manual" | tail -n +4 | while read -r old; do [[ -z $old ]] || kubectl -n stock-demo delete job "$old" --wait=true; done
}
run_backups() {
  local name; name=$(kubectl -n stock-demo get jobs -l app=stock-demo-pg-backup -o 'jsonpath={range .items[*]}{.status.conditions[?(@.type=="Complete")].status}{" "}{.status.completionTime}{" "}{.metadata.name}{"\n"}{end}' | awk '$1=="True"' | sort -r -k2,2 | head -n1 | awk '{print $3}')
  [[ -n $name ]] || { echo 'no successful backup yet' >&2; return 1; }
  kubectl -n stock-demo logs "job/$name"
}
run_restore() {
  local dump=$1 target=${2:-stockdemo_restore_check} name start active file
  [[ $dump =~ ^stockdemo-[0-9]{8}T[0-9]{6}Z\.dump$ ]] || { echo 'invalid dump name' >&2; return 2; }
  [[ $target == stockdemo_restore_check || $target == stockdemo ]] || { echo 'invalid restore target' >&2; return 2; }
  if [[ $target == stockdemo && ${DEMO_HOST_CONFIRM_RESTORE:-} != stockdemo ]]; then echo 'FAIL: set DEMO_HOST_CONFIRM_RESTORE=stockdemo' >&2; return 1; fi
  active=$(kubectl -n stock-demo get jobs -o 'jsonpath={range .items[*]}{.metadata.name}{" "}{.metadata.labels.app}{" "}{.metadata.ownerReferences[0].name}{" "}{.status.conditions[?(@.type=="Complete")].status}{" "}{.status.conditions[?(@.type=="Failed")].status}{"\n"}{end}')
  while read -r name app _ complete failed; do
    [[ -z $name || $complete == True || $failed == True ]] && continue
    if [[ $target == stockdemo_restore_check && $app == stock-demo-pg-restore ]]; then echo 'FAIL: restore Job already active' >&2; return 1; fi
  done <<< "$active"
  restore_patch=0; daily_patch=0; backup_patch=0
  restore_recover() {
    local saved=$restore_status; trap - EXIT
    [[ $restore_patch == 0 ]] || kubectl -n stock-demo patch deployment grafana --type=merge -p '{"spec":{"replicas":1}}' || printf 'WARN: could not restore Grafana replicas\n' >&2
    [[ $daily_patch == 0 ]] || kubectl -n stock-demo patch cronjob stock-demo-daily --type=merge -p '{"spec":{"suspend":false}}' || printf 'WARN: could not resume stock-demo-daily\n' >&2
    [[ $backup_patch == 0 ]] || kubectl -n stock-demo patch cronjob stock-demo-pg-backup --type=merge -p '{"spec":{"suspend":false}}' || printf 'WARN: could not resume stock-demo-pg-backup\n' >&2
    exit "$saved"
  }
  if [[ $target == stockdemo ]]; then
    trap 'restore_status=$?; restore_recover' EXIT
    local cj suspended
    for cj in stock-demo-daily stock-demo-pg-backup; do
      suspended=$(kubectl -n stock-demo get cronjob "$cj" -o 'jsonpath={.spec.suspend}')
      if [[ $suspended != true ]]; then kubectl -n stock-demo patch cronjob "$cj" --type=merge -p '{"spec":{"suspend":true}}'; if [[ $cj == stock-demo-daily ]]; then daily_patch=1; else backup_patch=1; fi; fi
    done
    active=$(kubectl -n stock-demo get jobs -o 'jsonpath={range .items[*]}{.metadata.name}{" "}{.metadata.labels.app}{" "}{.metadata.ownerReferences[0].name}{" "}{.status.conditions[?(@.type=="Complete")].status}{" "}{.status.conditions[?(@.type=="Failed")].status}{"\n"}{end}')
    while read -r name app owner complete failed; do
      [[ -z $name || $complete == True || $failed == True ]] && continue
      if [[ $app == stock-demo-pg-backup || $app == stock-demo-pg-restore || $name == stock-demo-backfill || $name == stock-demo-daily-* || $owner == stock-demo-daily ]]; then echo 'FAIL: active Job prevents restore' >&2; return 1; fi
    done <<< "$active"
    kubectl -n stock-demo patch deployment grafana --type=merge -p '{"spec":{"replicas":0}}'; restore_patch=1
    kubectl -n stock-demo wait --for=delete pod -l app=grafana --timeout=120s
  fi
  start=$(date +%s); name="stock-demo-pg-restore-$(date -u +%Y%m%d%H%M%S)"
  file=$(mktemp)
  cat > "$file" <<'YAML'
apiVersion: batch/v1
kind: Job
metadata:
  name: JOB_NAME
  namespace: stock-demo
  labels: {app: stock-demo-pg-restore}
spec:
  backoffLimit: 0
  activeDeadlineSeconds: 840
  ttlSecondsAfterFinished: 86400
  template:
    metadata: {labels: {app: stock-demo-pg-restore}}
    spec:
      restartPolicy: Never
      automountServiceAccountToken: false
      securityContext: {runAsNonRoot: true, runAsUser: 70, runAsGroup: 70, fsGroup: 70, seccompProfile: {type: RuntimeDefault}, appArmorProfile: {type: Localhost, localhostProfile: stock-demo-default}}
      containers:
      - name: restore
        image: postgres:17-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73
        command: [sh, -c]
        args:
        - |
          set -eu
          if [ "$TARGET_DB" = stockdemo ]; then
            pg_restore --single-transaction --exit-on-error --clean --if-exists --no-owner -d stockdemo "/backups/$DUMP_FILE"
            exit
          fi
          scratch=stockdemo_restore_check
          cleanup() {
            dropdb --if-exists --maintenance-db=stockdemo "$scratch"
            present=$(psql -h "$PGHOST" -U "$PGUSER" -d stockdemo -Atc "SELECT count(*) FROM pg_database WHERE datname='$scratch'")
            [ "$present" = 0 ] || { echo 'scratch database still exists'; exit 1; }
            echo 'scratch database removed'
          }
          trap cleanup EXIT
          dropdb --if-exists --maintenance-db=stockdemo "$scratch"
          createdb --maintenance-db=stockdemo "$scratch"
          pg_restore --no-owner --no-privileges -d "$scratch" "/backups/$DUMP_FILE"
          psql -h "$PGHOST" -U "$PGUSER" -d stockdemo -Atc "SELECT tablename FROM pg_tables WHERE schemaname='public'" | sort -u > /tmp/live
          psql -h "$PGHOST" -U "$PGUSER" -d "$scratch" -Atc "SELECT tablename FROM pg_tables WHERE schemaname='public'" | sort -u > /tmp/restored
          [ -s /tmp/restored ] || { echo 'MISMATCH: no restored tables'; exit 1; }
          sort -u /tmp/live /tmp/restored > /tmp/union
          while IFS= read -r table; do
            if ! grep -Fxq "$table" /tmp/live || ! grep -Fxq "$table" /tmp/restored; then echo "MISSING $table"; exit 1; fi
            query=$(psql -h "$PGHOST" -U "$PGUSER" -d stockdemo -Atc "SELECT format('SELECT count(*) FROM public.%I', '$table')")
            live=$(psql -h "$PGHOST" -U "$PGUSER" -d stockdemo -Atc "$query")
            query=$(psql -h "$PGHOST" -U "$PGUSER" -d stockdemo -Atc "SELECT format('SELECT count(*) FROM public.%I', '$table')")
            restored=$(psql -h "$PGHOST" -U "$PGUSER" -d "$scratch" -Atc "$query")
            if [ "$live" = "$restored" ]; then echo "MATCH $table $live"; else echo "MISMATCH $table live=$live restored=$restored"; exit 1; fi
          done < /tmp/union
        env:
        - {name: PGHOST, value: stock-demo-pg}
        - {name: PGUSER, value: stockdemo}
        - {name: DUMP_FILE, value: DUMP_NAME}
        - {name: TARGET_DB, value: TARGET_NAME}
        - name: PGPASSWORD
          valueFrom: {secretKeyRef: {name: stock-demo-pg, key: password}}
        resources:
          requests: {cpu: 50m, memory: 128Mi}
          limits: {cpu: 500m, memory: 512Mi}
        securityContext: {runAsNonRoot: true, runAsUser: 70, runAsGroup: 70, readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}, seccompProfile: {type: RuntimeDefault}}
        volumeMounts:
        - {name: backups, mountPath: /backups, readOnly: true}
        - {name: tmp, mountPath: /tmp}
      volumes:
      - name: backups
        persistentVolumeClaim: {claimName: stock-demo-pg-backups}
      - name: tmp
        emptyDir: {}
YAML
  sed -e "s/JOB_NAME/$name/g" -e "s/DUMP_NAME/$dump/g" -e "s/TARGET_NAME/$target/g" "$file" > "${file}x"
  mv "${file}x" "$file"
  kubectl -n stock-demo apply -f "$file"; rm -f "$file"
  if ! wait_job_terminal "$name" 900; then kubectl -n stock-demo logs "job/$name" || true; kubectl -n stock-demo delete job "$name" --wait=true || true; return 1; fi
  kubectl -n stock-demo logs "job/$name"
  printf 'elapsed seconds: %s\n' "$(( $(date +%s) - start ))"
  local completed; completed=$(kubectl -n stock-demo get job "$name" -o 'jsonpath={.status.conditions[?(@.type=="Complete")].status}') || return 1
  [[ $completed == True ]] || return 1
  if [[ $target == stockdemo ]]; then restore_status=0; restore_recover; fi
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
browser_check() {
  local ip name result code version encoding failures=0
  result=
  if ip=$(tailscale ip -4) && [[ -n $ip ]] && name=$(tailnet_name); then
    result=$(curl -sS --max-time 30 --http2 --resolve "$name:443:$ip" -H 'Accept-Encoding: gzip' -o /dev/null -w '%{http_code} %{http_version} %header{content-encoding}' "https://$name/api/health") || result=
  fi
  read -r code version encoding <<< "$result"
  if [[ ${code:-} == 200 && ${version:-} == 2 ]]; then printf '%s\n' 'PASS: grafana HTTPS over tailnet (HTTP/2)'; else printf '%s\n' 'FAIL: grafana HTTPS over tailnet (HTTP/2)'; failures=$((failures + 1)); fi
  if [[ ${code:-} == 200 && ${encoding:-} == gzip ]]; then printf '%s\n' 'PASS: grafana responses gzip-compressed'; else printf '%s\n' 'FAIL: grafana responses gzip-compressed'; failures=$((failures + 1)); fi
  [[ $failures -eq 0 ]]
}
case ${1:-deploy} in
  deploy) [[ $# -le 1 ]] || { usage; exit 2; }; run_deploy ;;
  rollback) [[ $# -eq 1 ]] || { usage; exit 2; }; run_rollback ;;
  status) [[ $# -eq 1 ]] || { usage; exit 2; }; run_status ;;
  browser-check) [[ $# -eq 1 ]] || { usage; exit 2; }; browser_check ;;
  backup-now) [[ $# -eq 1 ]] || { usage; exit 2; }; run_backup_now ;;
  backups) [[ $# -eq 1 ]] || { usage; exit 2; }; run_backups ;;
  restore)
    [[ $# -ge 2 && $# -le 4 ]] || { usage; exit 2; }
    dump=$2; target=stockdemo_restore_check
    if [[ $# -gt 2 ]]; then [[ $# -eq 4 && $3 == --to ]] || { usage; exit 2; }; target=$4; fi
    run_restore "$dump" "$target" ;;
  *) usage; exit 2 ;;
esac
