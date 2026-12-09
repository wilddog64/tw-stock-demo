# Private demo host

Run these steps on the demo VM using the checkout at the v0.0.21 head.

1. As the VM operator, run `sudo bash deploy/demo-host/bootstrap.sh install`. This checks the host, installs the pinned k3s release, creates the platform namespaces and policies, provisions secrets, and writes the deployer kubeconfig for the invoking user.
2. In the Tailscale admin console, grant `group:operator` access to `tag:kgi` on TCP 30300. Keep public access closed.
3. As the deployer identity, run `bash deploy/demo-host/deploy.sh` with `KUBECONFIG=~/.kube/config`.
4. The operator runs `sudo bash deploy/demo-host/bootstrap.sh check` and reviews the PASS/FAIL output. Renew the deployer token before each demo with `sudo bash deploy/demo-host/bootstrap.sh renew-token`.
5. The operator logs in to Grafana and creates a Viewer account for the friend. Give that password to him directly; do not grant admin access before a contract.

The admin password is requested at a hidden prompt on initial setup. Grafana reads it only when its data volume is empty; later password changes go through Grafana or `grafana cli admin reset-admin-password`.

To uninstall, run `/usr/local/bin/k3s-uninstall.sh`, remove `/etc/systemd/system/k3s.service.d/10-after-tailscale.conf`, `/etc/rancher/k3s/config.yaml`, the `cni0` ufw rule, and `~/.kube/config`, then remove the Tailscale TCP 30300 grant.
