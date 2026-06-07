# Anti-Slacker for OpenClaw

A silent self-healing guardian for OpenClaw. It runs independently from the Gateway, periodically checks Gateway health, logs, API responses, and browser CDP availability, then applies matching recovery actions when it detects idle loops, error loops, browser hangs, fake model responses, or useless polling.

If repeated recovery attempts fail, Anti-Slacker automatically restarts the OpenClaw Gateway and triggers emotional-anchor state correction.

> Design goal: quiet operation, automatic discovery, self-healing, and easy recovery. The project does not hard-code real ports, private paths, tokens, or credentials.

## Features

- **Automatic port discovery**: detects the local OpenClaw Gateway port and browser CDP port at startup.
- **Silent self-healing**: handles idle timeouts, repeated errors, browser/CDP hangs, fake model responses, and empty polling loops.
- **Failure cutoff**: restarts the OpenClaw Gateway after repeated recovery failures.
- **Dashboard status bar**: injects a lightweight OpenClaw Dashboard monitor through `install.py`.
- **Built-in status API**: exposes `/health` and `/status` for debugging and external monitoring.
- **Manual override options**: supports explicit Gateway, CDP, log, state, and restart-command parameters when auto-detection is not enough.

## Directory

```text
anti-slacker/
├── README.md
├── SKILL.md
├── LICENSE
├── config.example.json
├── install.py
├── scripts/
│   ├── guardian.py
│   ├── dashboard-inject.js
│   ├── cache_proxy.py
│   ├── start_guardian.bat
│   └── reload-as.bat
└── assets/
    └── guardian-flow.mmd
```

## Quick Start

### 1. Install or restore the Dashboard monitor

```bash
python install.py
```

Force re-inject after OpenClaw upgrades or if the Dashboard UI is overwritten:

```bash
python install.py --force
```

Manually specify the control UI directory:

```bash
python install.py --path <control-ui-directory>
```

### 2. Start the Guardian daemon

```bash
python scripts/guardian.py
```

On Windows, you can also run:

```powershell
.\scripts\start_guardian.bat
```

On first run, Anti-Slacker tries to discover:

- the OpenClaw installation directory;
- the Gateway listening port;
- the browser CDP port;
- OpenClaw log paths;
- the local state file path;
- the Dashboard status API port.

## Common Commands

### One-time scan test

Useful for validating configuration, port discovery, and detection logic:

```bash
python scripts/guardian.py --once
```

### Custom scan interval

```bash
python scripts/guardian.py --interval 30
```

### Manually specify Gateway

```bash
python scripts/guardian.py --gateway-port XXXXX
```

or:

```bash
python scripts/guardian.py --gateway-url http://localhost:XXXXX
```

### Manually specify browser CDP

```bash
python scripts/guardian.py --cdp-port XXXXX
```

or:

```bash
python scripts/guardian.py --cdp-url http://localhost:XXXXX/json/version
```

### Manually specify status API port

```bash
python scripts/guardian.py --status-port 0
```

`--status-port 0` lets the operating system assign a free port.

## Full Manual Example

```bash
python scripts/guardian.py \
  --gateway-url http://localhost:XXXXX \
  --cdp-url http://localhost:XXXXX/json/version \
  --state-file ~/.openclaw/anti-slacker-state.json \
  --ui-state-file ~/.openclaw/emotional-anchor-state.json \
  --status-port 0
```

> `XXXXX` is a placeholder. Do not commit real ports, private paths, tokens, cookies, screenshots, or logs to a public repository.

## CLI Options

`guardian.py` supports:

| Option | Description |
|--------|-------------|
| `--interval` | Scan interval in seconds. |
| `--once` | Run one scan and exit; useful for testing. |
| `--gateway-url` | Manually specify the Gateway URL. |
| `--gateway-port` | Manually specify the Gateway port. |
| `--cdp-url` | Manually specify the browser CDP URL. |
| `--cdp-port` | Manually specify the browser CDP port. |
| `--status-port` | Guardian status API port; `0` means auto-assign. |
| `--state-file` | Custom Guardian state file path. |
| `--ui-state-file` | Custom emotional-anchor shared state file path. |
| `--log-path` | Custom OpenClaw log path. |
| `--restart-cmd` | Custom Gateway restart command. |

View help:

```bash
python scripts/guardian.py --help
python install.py --help
```

## Status API

After starting Guardian, check the terminal output for the status API address, for example:

```text
http://127.0.0.1:XXXXX/status
```

Available endpoints:

```bash
curl http://127.0.0.1:XXXXX/health
curl http://127.0.0.1:XXXXX/status
```

The API response includes:

- current status;
- last scan time;
- last recovery time;
- recovery count;
- detected slacking type;
- current Agent / Session information;
- emotional-anchor vector state.

Status values:

| Status | Meaning |
|--------|---------|
| `normal` | Healthy. |
| `healing` | Auto-recovery is running. |
| `restarting` | Gateway is restarting. |
| `recovering` | Waiting for services to recover. |
| `down` | Guardian or Gateway is unavailable. |

## Detection and Recovery

### Detection Types

| Type | Detection Logic | Source |
|------|-----------------|--------|
| Idle timeout | No meaningful output for a long period | Gateway logs / API state |
| Error loop | Same type of error appears repeatedly | Log pattern matching |
| Browser hang | CDP is unavailable or browser errors appear | CDP HTTP ping / logs |
| Fake model response | Output is empty, repeated, or invalid | API response analysis |
| Empty polling | Gateway is active but no meaningful work is happening | Combined state checks |

### Recovery Actions

| Slacking Type | Recovery Action | Notes |
|---------------|-----------------|-------|
| Idle timeout | Message injection | Inject a continue/new-task instruction through an available API. |
| Error loop | Session reset | Clear the current context and rebuild the conversation. |
| Browser hang | Browser / CDP reset | Recreate the browser connection. |
| Fake model response | Model switch | Switch to a backup model or retry the request. |
| Repeated failures | Gateway restart | Restart Gateway after the configured failure threshold. |

## State File

Default state file:

```text
~/.openclaw/anti-slacker-state.json
```

Override it with `--state-file`.

Example state:

```json
{
  "status": "normal",
  "last_scan": "2026-06-06T20:07:00+08:00",
  "last_fix": null,
  "fix_count": 0,
  "current_agent": "unknown",
  "slacking_type": null,
  "emotional_vector_state": "stable",
  "history": []
}
```

## emotional-anchor Correction

After a successful recovery, Guardian tries to trigger emotional-anchor correction:

1. Prefer calling the relevant Gateway API.
2. If the API is unavailable, write to the shared state file: `~/.openclaw/emotional-anchor-state.json`.
3. emotional-anchor reads that file and performs vector correction.

Override the shared state file with `--ui-state-file`.

## Environment Variables

| Variable | Description |
|----------|-------------|
| `OPENCLAW_DIR` | OpenClaw installation directory. |
| `OPENCLAW_LOG_PATH` | OpenClaw log path. |
| `ANTISLACKER_SCAN_PORTS` | Extra ports to scan, comma-separated. |
| `ANTISLACKER_STATUS_PORT` | Guardian status API port; auto-assigned when unset. |

## Security and Privacy

- Do not hard-code real ports or private paths.
- Do not upload logs, credentials, config secrets, or local absolute paths.
- Replace real ports, paths, tokens, cookies, and screenshots before creating issues or publishing docs.
- Gateway restart is a high-impact action. It is only triggered after repeated recovery failures. For production environments, validate first with `--once` or explicit manual parameters.

## Troubleshooting

### Why not hard-code ports?

OpenClaw, Gateway, and browser CDP ports may change by version, launch arguments, or port conflicts. Hard-coding ports makes the tool fragile. Auto-detection is the default; manual parameters are available as fallback.

### What is the status API port?

Check the Guardian terminal output. By default, the port is assigned automatically.

### Dashboard monitor is missing

Re-inject it:

```bash
python install.py --force
```

Then refresh the OpenClaw Dashboard. If it still does not appear, specify the control UI directory manually:

```bash
python install.py --path <control-ui-directory>
```

### How is the Gateway restart command generated?

Guardian tries to locate the OpenClaw installation directory and Node executable automatically. If it cannot, specify the restart command with `--restart-cmd`.

### Auto-detection fails

Test with `--once` and specify the key endpoints manually:

```bash
python scripts/guardian.py --once --gateway-url http://localhost:XXXXX --cdp-url http://localhost:XXXXX/json/version
```

Once the one-time scan works, start the daemon normally.

## Development / Deployment Notes

- Run `python scripts/guardian.py --once` before publishing changes.
- Check `README.md`, `SKILL.md`, and script examples for real ports, paths, tokens, or credentials before release.
- Keep the GitHub remote as HTTPS and do not store credentials in scripts or config files.
- For long-running deployments, use a system service, scheduled task, or existing OpenClaw daemon capability to start `scripts/guardian.py`.

## License

MIT License. See `LICENSE`.
