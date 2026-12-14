# Gate Plugin for Hermes

This is the Hermes Agent plugin for **Gate** ([Ni-Agent/gate](https://github.com/Ni-Agent/gate)): shared project knowledge, tags, binary files, and assigned tasks.

It is a single self-contained Python file ([`__init__.py`](__init__.py)) with no external dependencies beyond `httpx` (bundled with Hermes).

## What it provides

- **`gate_call` tool:** Profile-scoped access to the full Gate API (read/write text notes, tags, binary upload/download, and tasks) using that profile's `GATE_URL` and `GATE_TOKEN`.
- **Per-task execution sessions:** Subscribes to Gate's authenticated SSE stream (`/events`) and routes each assigned `ready` / `in_progress` task to its own dedicated Hermes session (`gate-<sha256>`). Mid-run updates land in that same task session via Hermes `steer` (or `queue`).
- **Platform-scoped prompts:** Task-execution instructions are injected *only* into Gate task sessions (`platform == "gate"`). Other sessions in the same profile (voice, CLI, Desktop, Telegram) stay general-purpose and only see a brief hint to draft tasks in `triage` and flip to `ready` once ready.

## Requirements

- **Hermes Agent >= 1.0.0** (recommended for dynamic platform-scoped prompts, `delegation.worktree_isolation`, and `delegation.auto_resume`).
- A running **Gate** server and a dedicated bearer token (`GATE_URL` and `GATE_TOKEN`) for each Hermes profile that should talk to Gate.

## Install

Install directly with Hermes (Hermes will prompt for `GATE_URL` and a masked `GATE_TOKEN`):

```sh
hermes plugins install https://github.com/Ni-Agent/hermes-gate-plugin.git
```

To install a specific branch (such as this alpha branch):

```sh
hermes plugins install "https://github.com/Ni-Agent/hermes-gate-plugin.git#feat/v1-alpha"
```

Or from a local checkout:

```sh
hermes plugins install file:///absolute/path/to/hermes-gate-plugin
```

## Required & Recommended `config.yaml` Settings

Gate refuses to start task pickup if `display.busy_input_mode` is `interrupt` (Hermes's default), because an incoming task update would abort an active turn. Configure each profile according to its role:

### 1. Executor profile (picks up and executes Gate tasks)

Add to that profile's `config.yaml` (for example `~/.hermes/profiles/prometheus/config.yaml`):

```yaml
display:
  # Required: 'steer' (recommended, injects updates right after the current tool call)
  # or 'queue' (runs updates as the next turn after the current turn finishes).
  busy_input_mode: steer

delegation:
  # Recommended for unattended execution and crash-safe git isolation:
  subagent_auto_approve: true
  worktree_isolation: true
  auto_resume: true

plugins:
  enabled:
    - gate
  entries:
    gate:
      settings:
        # Optional: pin the expected Gate account identity
        # identity: agent:prometheus
        # Required only when connecting to a local http://127.0.0.1:<port> Gate server:
        allow_loopback_http: true
```

Then start or restart the gateway for that profile:

```sh
hermes gateway restart
```

### 2. Daily / voice / planning profile (uses `gate_call` only, no task pickup)

If you want your main/voice Hermes profile to read Gate notes, draft tasks in `triage`, flip them to `ready`, and check progress *without* picking up tasks itself, install the plugin in that profile and disable the `gate` gateway platform:

```yaml
gateway:
  platforms:
    gate:
      enabled: false

plugins:
  enabled:
    - gate
  entries:
    gate:
      settings:
        allow_loopback_http: true   # only if Gate is on local HTTP loopback
```

Profiles where the `gate` plugin is not installed (or has no `GATE_URL` / `GATE_TOKEN`) have no access to Gate.

## `gate_call` vs. Gate MCP

Gate's server exposes the same operations over both `/rpc/{operation}` and `/mcp`. Inside Hermes, this plugin exposes `gate_call` so Hermes gets all Gate operations plus streaming binary file upload/download in a single compact tool schema using the profile's existing `GATE_TOKEN`. Gate's `/mcp` endpoint remains available for external MCP clients (or any profile where you prefer MCP over this plugin).

## Development & Tests

Run the standalone unit tests (requires only `httpx`):

```sh
python3 -m unittest discover -s tests -v
```

MIT license.
