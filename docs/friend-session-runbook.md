# Friend session runbook (v0.0.21 live check E2, optional E3)

Purpose: prove that the viewer can open Grafana through the Cloudflare link, from their own device and network. Optional
E3 adds a read-only probe of the public address from a second vantage point.

Never write the friend's name or email, the host's address or name, the Cloudflare hostname, the tunnel token or any
password into notes, chat, screenshots or the evidence. Use the placeholders `<cloudflare-link>`, `<friend-email>` and
`<public-address>`.

## Before the session

Scheduling:

- Pick a time when both of you are online and the host is up. E2 needs no market data to pass, but the dashboard looks
  better while tiles move. Weekday trading hours are 09:00-13:35 Taipei (17:00-21:35 Pacific, Sunday to Thursday, in
  winter).
- Allow 30 minutes. Do E2 first; E3 is five minutes more.
- Tell the friend to expect an email with a six-digit code from Cloudflare, and to have a second browser or a phone ready.

Prepare:

1. On the demo host, from the repo checkout, run `sudo ./deploy/demo-host/bootstrap.sh check`. Every line must PASS,
   including cloudflared. Stop and fix before the session if anything FAILs.
2. In the Cloudflare dashboard, confirm the tunnel connector is Healthy and the Access application still has one Allow
   policy naming exactly the two approved addresses, with one-time PIN on.
3. From your own Mac, run `curl -sS -o /dev/null -w '%{http_code}\n' --max-time 10 <cloudflare-link>`. Expect `302`
   (redirect to Access). Any `200` means Access is not in front: stop and fix.
4. Sign in to Grafana as admin (in a session not shared with the friend) and create the friend's account: Administration,
   Users, New user. Role **Viewer**. Never Admin or Editor before a contract. Set a one-time password.
5. Give the password to the friend directly, out of band (a call or a messenger, not the same channel as the link, and not
   in this repo or a ticket). Ask them to change it after the first login.
6. Check that `<friend-email>` is one of the two approved addresses. If not, the PIN will never arrive; see the failure
   table.

## During the session

E2, operator first.

1. Open `<cloudflare-link>` in a private window. Expect the Cloudflare Access sign-in page asking for an email.
2. Enter an approved address. Expect "check your email". Capture the time you pressed the button.
3. Enter the PIN from the email. Expect a redirect to the Grafana login page. Capture the time the PIN arrived.
4. Log in to Grafana with the account you are testing (your own Viewer test login, or admin from a private window).
   Expect the Grafana home page.
5. Open the dashboard list and the TAIEX and stock dashboards. Expect panels with data, no red warning triangles, no
   "No data" outside what the market-closed note explains. Capture one screenshot per dashboard.

E2, friend, from their own device and network. Do not share a screen of the PIN email.

6. Friend opens `<cloudflare-link>`. Expect the same Access page.
7. Friend enters `<friend-email>`. Expect the PIN email within two minutes. If their company mail filters it, check spam
   and quarantine first.
8. Friend enters the PIN. Expect the Grafana login page.
9. Friend logs in with the Viewer account. Expect the Grafana home page, then the dashboards from step 5.
10. Friend confirms they cannot open Administration or Connections (Viewer has no admin menus). Capture a screenshot of
    the menu without personal data.
11. Friend signs out and reloads the link. Expect Access to ask for the PIN again once its session expires, or the
    Grafana login page while the Access session is still valid. Either is fine; note which.

E3, optional, from the friend's network. Read-only; it sends no payload.

12. Run:

        curl -sS -o /dev/null -w '%{http_code}\n' --max-time 10 https://<public-address>/
        nc -vz <public-address> 443

    Record both outputs and the time. Do not post the address itself in the evidence.
13. Expected by design: the host listens only on the tailnet interface and the Cloudflare link is the only public path.
    An open TCP 443 or an HTTP answer means something else answers on that address (for example a router rule or another
    device). This relates to the open P2 about the public address answering TCP 443 while the VM listens only on the
    tailnet interface. A second vantage point tells us whether the answer comes from the internet at large or only from
    the operator's own network.
14. If the friend owns or manages the network that holds the public address, ask what their router exposes: any
    port-forward to 443, UPnP mappings, or a "DMZ host" setting. If they do not, skip this question and record only the
    probe output.

## Pass and fail criteria

E2 passes when all of these hold:

- The operator completed steps 1-5 and the friend completed steps 6-9, each through the PIN and the Grafana login.
- The friend's account is Viewer and step 10 shows no admin menus.
- A stranger path stays closed: step 3 of the preparation gave `302`, not `200`.
- Dashboards render data on both devices (empty only where the market-closed note explains it).

E2 fails if any step stops at an error, the PIN never arrives after one resend and a spam check, Grafana shows the
friend more than Viewer, or the dashboards are empty for a reason the market does not explain.

E3 has no pass or fail. It records what a second vantage point sees. A change from the first vantage point is a finding
to add to the open P2 doc.

## If something fails

| Symptom | Likely cause and action |
|---|---|
| PIN email does not arrive | Wait two minutes, then resend once. Check spam and quarantine. Company mail often filters one-time-PIN mail. Do not retry many times; Cloudflare rate-limits. If filtered, the operator changes the Access policy in the Cloudflare dashboard to use another approved address (the policy names exactly two). The friend cannot do this. Record that the first address was filtered. |
| Access says the email is not allowed (403 or "not authorized") | The address is not in the Allow policy, or has a typo or different spelling of the domain. Operator checks the policy in the dashboard. Do not widen the policy to a domain or "everyone". |
| Access page loops back to sign-in | Blocked cookies or a privacy extension. Retry in a private window with extensions off. |
| Access passes but the page shows a Cloudflare error (502, 1033) | The tunnel is down or the route is wrong. Operator checks the connector is Healthy and runs `sudo ./deploy/demo-host/bootstrap.sh check` on the host. Do not keep the friend waiting: reschedule. |
| Grafana login fails | Wrong password or typo. Operator resets it in Grafana (Administration, Users) and gives the new one directly. Do not paste it into chat with the link. |
| Grafana logs in but is an admin or editor | Stop. Operator sets the role to Viewer at once, then restarts from step 6. |
| Dashboard empty or panels show errors | Outside trading hours some live tiles keep the last close; that is expected. Otherwise see the Troubleshooting table in `docs/operations.md` (datasource uid `tw-stock-pg`, sidecar, poller). Capture the panel error text. |
| `curl` in E3 times out or is refused | Expected result for a closed port. Record it. |

## After the session

Hand these to Claude, who writes the live E2 asset and marks the spec LIVE-VERIFIED in the k3d-manager repo:

- Date and time with time zone for each of steps 1-5 and 6-9, and for E3 if run.
- Which steps passed and which failed, with the failure text if any.
- Whether the PIN email arrived, how long it took, and whether a filtered address forced a policy change.
- Screenshots of the Access page, the Grafana home page, and one dashboard per person. Crop out email addresses, the
  hostname, the address bar, user names and any IP.
- The output of the `check` command from the preparation, and the E3 probe outputs if run.
- The friend's role as seen in Grafana (Viewer) and the date the password was changed.

Afterwards, remove any extra address you added to the Access policy, rotate the friend's Grafana password if it was ever
sent over a shared channel, and confirm `sudo ./deploy/demo-host/bootstrap.sh check` still passes.
