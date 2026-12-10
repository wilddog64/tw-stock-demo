# Private demo host

## One command

From the operator's Mac, run the wrapper with the SSH alias and exact 40-character commit to install:

```sh
bash deploy/demo-host/install-remote.sh <ssh-host> <40-hex-ref>
```

It checks out that commit on the host, runs bootstrap install and check, deploys as the deployer, verifies the recorded
ref, then prints a phase summary. Type the sudo password in your terminal when prompted (possibly twice); on a first
install only, bootstrap may also ask for the Grafana admin password. Repeated installs stop and start k3s and rotate
the oldest datastore backup, and deploy restarts Grafana. Do not run it during a live demo. `--skip-install --drills`
runs the deploy and scratch-database restore drill without sudo or a terminal, so Claude can run those phases. A drill
during market hours can report a row-count difference for rows written after the dump.

`make demo-host-install HOST=<ssh-host> REF=<40-hex-ref>` is equivalent. Add `ARGS="--skip-install --drills"` for the
drill-only form. Set both `PUBLIC_ADDR` and `PROBE_CONTROL_ADDR` to run the public-port probe; the control address
must be reachable on TCP 30300 before closed ports can pass.

Enable **HTTPS Certificates** in the Tailscale admin console DNS page before installation. Issuing the certificate publishes the machine's tailnet DNS name in public Certificate Transparency logs; the listener stays tailnet-only. On the operator's Mac, enable Tailscale DNS with `tailscale set --accept-dns=true`.

Open Grafana at `https://<machine>.<tailnet DNS name>/`. Run `bash deploy/demo-host/deploy.sh browser-check` as the deployer to verify HTTP/2 and gzip. Serve also listens on the tailnet IPv6 address and adds `Tailscale-User-*` headers, which Grafana ignores because auth proxy is off.

Run these steps on the demo VM using the checkout at the v0.0.21 head.

1. As the VM operator, run `sudo bash deploy/demo-host/bootstrap.sh install`. This checks the host, installs the pinned k3s release, creates the platform namespaces and policies, provisions secrets, and writes the deployer kubeconfig for the invoking user.
2. In the Tailscale admin console, grant `group:operator` access to `tag:kgi` on TCP 30300 and 443. Keep public access closed. The grant matches user-owned devices only: a tagged device acts as its tag, not as its user, so it cannot open Grafana through this grant. Browse from a user-owned device, or use the Cloudflare link below.
3. As the deployer identity, run `bash deploy/demo-host/deploy.sh deploy` with `KUBECONFIG=~/.kube/config`. `status` shows the recorded refs; `rollback` reapplies the previous ref, or the current ref after a failed deploy. Rollback affects workloads only: it does not prune objects added later or undo schema/data changes. Keep schema changes expand-only; use a database restore for destructive data or schema mistakes.
4. The operator runs `sudo bash deploy/demo-host/bootstrap.sh check` and reviews the PASS/FAIL output. Renew the deployer token before each demo with `sudo bash deploy/demo-host/bootstrap.sh renew-token`.
5. The operator logs in to Grafana and creates a Viewer account for the friend. Give that password to him directly; do not grant admin access before a contract.

The admin password is requested at a hidden prompt on initial setup. Grafana reads it only when its data volume is empty; later password changes go through Grafana or `grafana cli admin reset-admin-password`.

## Database backup and restore

The nightly backup runs at 20:00 UTC and keeps the seven newest dumps on the VM's 2Gi backup volume. These copies cover bad deploys, writes, and corruption, but not loss of the VM. Run `deploy.sh backup-now` to take a dump immediately; `deploy.sh backups` prints the latest successful backup's kept list and sizes.

Rehearse a restore with `deploy.sh restore stockdemo-YYYYMMDDTHHMMSSZ.dump`. It restores into `stockdemo_restore_check`, compares exact row counts, then removes that scratch database. Run `backup-now` immediately before a drill because counts can differ from rows written since the last dump. To restore live data, explicitly set `DEMO_HOST_CONFIRM_RESTORE=stockdemo` and add `--to stockdemo`. This pauses scheduled jobs and Grafana while the atomic restore runs, then restores their prior running state. Backups are on the same VM; off-host copies are required before collecting non-re-fetchable KGI intraday data.

## Restore the k3s datastore

The bootstrap install saves a root-only copy before acting on an existing datastore. To restore manually, stop k3s; move the current `/var/lib/rancher/k3s/server/db/` aside (do not merge SQLite WAL files); copy `db/`, `token`, `cred/`, and `tls/` from one `/var/lib/demo-host-backups/k3s-*` copy back to their original locations; then start k3s. Uninstall also removes `/var/lib/demo-host-backups`.

To uninstall, run `tailscale serve --https=443 off` and remove TCP 443 from the tailnet grant. Run `/usr/local/bin/k3s-uninstall.sh`, then `sudo apparmor_parser -R /etc/apparmor.d/stock-demo-default` and remove `/etc/apparmor.d/stock-demo-default`; remove `/etc/systemd/system/k3s.service.d/10-after-tailscale.conf`, `/etc/rancher/k3s/config.yaml`, the `cni0` ufw rule, and `~/.kube/config`, then remove the Tailscale TCP 30300 grant.

## AppArmor

Bootstrap loads a pinned upstream profile so container processes can signal their stacked peers. Pods naming it fail to start if it is missing. When k3s pins containerd >= v2.3.8-k3s1 on 2.3 or >= v2.4.3-k3s1 on 2.4 or later and its /contrib/apparmor/template.go contains the stacked peer rule, remove the profile references and deploy first; then unload and delete the host profile and verify postgres and pg_ctl denials remain at zero.

## Public link (Cloudflare)

1. Create an Access application for the whole hostname with an empty path. Add one Allow policy naming exactly the two approved email addresses and enable one-time-PIN login. Create this application before any route.
2. Create a remotely managed tunnel and its public hostname route to `http://grafana.stock-demo.svc.cluster.local:3000`. Turn on the route's **Protect with Access** setting and enter the Access application's AUD tag and team name. The connector then validates the Access token at the origin.
3. Run the one command above. The check reports `SKIP: cloudflared (no tunnel token)`.
4. On the host, run `sudo bash deploy/demo-host/bootstrap.sh tunnel-token` in a terminal and paste the tunnel token at the prompt.
5. Run `sudo bash deploy/demo-host/bootstrap.sh check` and confirm the cloudflared check passes.

The Access gate is dashboard state with no recurring probe. Deleting or loosening the Access application makes the Grafana login public; keep Grafana login enabled and anonymous access off. To uninstall, delete the route, tunnel and Access application, then run `kubectl delete ns demo-edge`.
