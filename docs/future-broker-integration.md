# Future: broker API integration (not planned)

**Status:** idea only, recorded 2026-12-04. Nothing here is built, scheduled or approved. Today tw-stock-demo is
read-only: it collects public delayed market data and draws dashboards. It holds no credentials and places no orders.

This note exists so that, if the demo ever grows into a real trading tool backed by a brokerage account with API access,
the work starts from the right questions instead of from code.

## Why it is different from everything else in this repo

Everything today is public data and a public dashboard. The worst failure is a wrong chart. A broker API adds real money
and account credentials, so the worst failure becomes an order nobody intended. The rules below exist to keep that
failure bounded.

## Stage 0 — decide before any code

| Question | Why it matters |
|---|---|
| Whose account, and who decides each trade? | Orders on someone else's money need a written agreement on decisions, losses and what happens if the software misbehaves. |
| Only the account owner, or other users too? | A personal tool trading its owner's account is the simple case. Trading or recommending trades for other people may require a licence in Taiwan (for example under 證券投資信託及顧問法). Get qualified advice before building anything for others. |
| Which broker, and what does its API offer? | Whether it has a simulation (paper-trading) mode, separate read-only and trading keys, IP allowlisting, and rate limits. |
| What is the most the app may lose in a day? | Sets the hard limits in Stage 4. |

## Stages

| Stage | What it adds | Credential it needs | Gate to the next stage |
|---|---|---|---|
| 1 | Broker API as a market-data source, alongside or replacing the public endpoints in `docs/data-sources.md` | read-only key | data matches the public sources for a few weeks |
| 2 | Strategy or signal output sent as **simulated** orders in the broker's paper-trading mode | simulation key | weeks of simulated results reviewed by the account owner |
| 3 | Real orders, **each approved by a person** before it is sent | trading key | every order in Stage 3 approved and reconciled |
| 4 | Hard limits, a kill switch and an audit log, enforced outside the strategy code | — | required before Stage 3 goes live, not after |

## Guardrails (apply from Stage 1)

- **Credentials** live in a secret store (Kubernetes Secret synced from Vault on the hub, or the OS keychain locally).
  Never in this repo, in logs, in dashboards or in chat messages. Read-only and trading keys are separate, and only the
  order-sending component ever sees the trading key. Lock the trading key to the hub's IP if the broker allows it.
- **No autonomous orders.** A model or a signal may *suggest* an order; a person approves each one. The approval uses a
  one-time code that expires, so an old approval cannot be replayed.
- **Hard limits outside the strategy:**
  - maximum order size and maximum position per symbol;
  - maximum daily loss;
  - an allowed-symbol list;
  - trading hours only.

  The kill switch cancels open orders and disables the trading key.
- **Audit log** of every suggested, approved, rejected, sent, filled and cancelled order, kept outside the app's own
  database.
- **Honest numbers.** Signals are shown with their past hit rates and a baseline (the v0.0.14 scorecard). Never use the
  words 預測 (prediction) or a buy/sell recommendation for other people.

## If it is ever opened to other users

Every concern above multiplies, per user: identity, abuse, cost and licensing. If the app adds an AI assistant for
visitors, its cost needs a global daily ceiling, because per-account limits are easy to get around with more accounts.
Precomputing daily commentary once per stock is cheaper and safer than a live chat per visitor.
