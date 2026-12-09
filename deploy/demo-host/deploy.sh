#!/usr/bin/env bash
set -euo pipefail
set +x
kubectl delete job stock-demo-backfill --ignore-not-found --wait=true
kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/demo-host/app | kubectl apply -f - -l 'demo-host/phase!=backfill'
kubectl rollout status statefulset/stock-demo-pg --timeout=300s
kubectl rollout status deployment/grafana --timeout=300s
kubectl kustomize --load-restrictor LoadRestrictionsNone deploy/demo-host/app | kubectl apply -f - -l 'demo-host/phase=backfill'
if ! kubectl wait --for=condition=complete job/stock-demo-backfill --timeout=1800s; then
  kubectl logs job/stock-demo-backfill
  exit 1
fi
