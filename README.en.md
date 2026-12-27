<p align="center">
  <img src="docs/overview/cover.svg" width="100%" alt="QQ Group Bot: Official QQ API chatbot built with NoneBot2, Cockpit-first routing, DeepSeek failover, and systemd guardian">
</p>

<p align="center">
  <strong>QQ Group Bot · Guarded Official QQ Group Q&amp;A Service</strong><br>
  Built on <strong>NoneBot2 2.5</strong> and the <strong>Official QQ Bot API</strong> with single-group allowlists, <strong>Cockpit-first / DeepSeek failover routing</strong>, and pause-on-uncertain delivery safeguards.
</p>

<p align="center">
  <a href="#reliability-safeguards">Safeguards</a> &ensp;·&ensp;
  <a href="#request-lifecycle">Lifecycle</a> &ensp;·&ensp;
  <a href="#quick-start">Quick Start</a> &ensp;·&ensp;
  <a href="README.md">简体中文</a>
</p>

---

## Reliability Safeguards

- **Strict Event Gate**: Accepts only plain-text `GroupAtMessageCreateEvent` mentions from allowlisted official `group_openid` bindings. Single concurrency, 10s per-user cooldown, and 60 calls/hour per group.
- **Primary → Fallback Model Routing**: Prefers local Cockpit over private Tailscale HTTPS (`20s` timeout), falls back once to official DeepSeek (`deepseek-flash`) on recoverable errors with a `60s` primary cooldown, and supports both `openai` and `gemini` API schemas.
- **Hash-Only Persistence & Pause on Uncertainty**: SQLite stores hashed metadata (never raw message bodies). If delivery outcome is unknown, the service persists `uncertain` and stays paused across restarts until manually inspected.
- **Co-Resident Host Protection**: Container capped at `256 MiB` RAM with a `systemd` guardian (`qq-pilot-guard.service`) that monitors existing host web services. Verified by **251 offline tests** and **9 Docker/systemd fault-injection drills**.

## Request Lifecycle

<p align="center">
  <img src="docs/overview/flow.svg" width="100%" alt="Request lifecycle from official @ mention through Cockpit/DeepSeek failover to uncertain-state pause guard">
</p>

## Quick Start

Requires Python 3.12+:

```bash
pip install -r requirements.lock
cp config.deepseek.example.json config.json
pytest
```

Store secrets outside Git using `scripts/store_qq_secret.py` and `scripts/store_proxy_secret.py`. See [docs/continuous-operation.md](docs/continuous-operation.md) and [docs/cockpit-deployment-2026-10-19.md](docs/cockpit-deployment-2026-10-19.md) for ECS Docker/systemd deployment and failover verification logs.

---

[App Setup (zh-CN)](docs/current-app-setup.md) · [Operations Manual (zh-CN)](docs/continuous-operation.md) · [Failover Verification (zh-CN)](docs/cockpit-deployment-2026-10-19.md) · [简体中文](README.md)
