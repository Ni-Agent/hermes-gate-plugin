Configure `display.busy_input_mode: steer` (or `queue`) in this profile's `config.yaml` before starting task pickup.

- Executor profile: see README.md for recommended `display`, `delegation`, and `plugins.entries.gate.settings` YAML, then run `hermes gateway restart` (or `hermes gateway start`).
- Planning/voice-only profile (no task pickup): set `gateway.platforms.gate.enabled: false` in `config.yaml`.
- Local HTTP Gate server (`http://127.0.0.1:<port>`): set `plugins.entries.gate.settings.allow_loopback_http: true`.
