# BrowserNERD

Global Antigravity 2.0 plugin for machine-level BrowserNERD bootstrap, per-project `.browsernerd/` scaffolding, doctor diagnostics, hash-pinned workspace trust, and repo-slugged workspace MCP stubs.

## Architecture

- **Global plugin (`~/.gemini/config/plugins/browsernerd`)**: Ships zero global MCP servers, zero custom subagents, and zero sidecars for App/CLI/IDE parity and minimal customization-pool footprint.
- **Per-project workspace stub (`<repo>/.agents/plugins/browsernerd-<repo-slug>/`)**: A 3-file bridge (`plugin.json`, `mcp_config.json`, `scripts/launch.py`) generated per opted-in repository. Multi-root safe: `<repo-slug>` is capped at 11 characters with a deterministic 4-character hash suffix on truncation so the MCP tool prefix (`mcp_browsernerd-<repo-slug>_mcp_`) stays <= 32 characters and passes `agy plugin validate --strict`.

## Slash Commands

- `/browsernerd-setup` — Bootstrap BrowserNERD on the current machine, onboard a repository with `.browsernerd/` and a workspace MCP stub, inspect secret key names, or review trust-hash status.

Two scoped rules load contextually:
- `rules/browsernerd-workspace.md` (`glob`: `.browsernerd/**, .agents/plugins/browsernerd-*/**`)
- `rules/browsernerd-qa-discipline.md` (`model_decision`)

## Prerequisites

- Python 3 (standard library only; no third-party packages required)
- `browsernerd` binary (built from `mcp-server/bin/browsernerd` or available on `PATH`)
- Chrome or Chromium for live browser sessions
- Optional on Linux: `Xvfb` and `openbox` (when both are on `PATH`, `machine-init` defaults to paired `browser.isolated_display: true` and `browser.headless: false`)

## Installation

```bash
# Dev mode (symlinks bin/browsernerd and ~/.gemini/config/plugins/browsernerd)
python3 -B scripts/install_global.py --source-dir /path/to/browserNerd --mode dev

# Portable mode (copies binary and plugin bundle)
python3 -B scripts/install_global.py --source-dir /path/to/browserNerd --mode portable
```

Flags: `--no-build`, `--isolated-display`, `--no-isolated-display`, `--link-dir <dir>`, `--json`, `--help`.

## Per-Project Onboarding

```bash
# 1. Machine readiness (idempotent)
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py machine-init
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py doctor --no-workspace

# 2. Onboard a repository (idempotent)
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py project-init --workspace /path/to/repo

# 3. Inspect secret custody file and populate value_env keys manually
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py env-path --workspace /path/to/repo

# 4. Verify merged config, secret keys, stub, and trust state
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py doctor --workspace /path/to/repo
```

Restart the workspace MCP server (or reload the window) after updating `secrets.env`.

## State & Secrets Custody

All runtime state lives under a single canonical host-local directory resolved in order:

1. `BROWSERNERD_PLUGIN_DATA` (if set; useful for isolated tests)
2. `${XDG_DATA_HOME:-~/.local/share}/browsernerd` (`0700`)

```text
<data-dir>/
├── machine.yaml                  # Layer 2 host config (auto_start: false)
├── trusted-workspaces.json       # 0600 SHA-256 trust ledger
├── sessions/
│   └── sessions.json             # Host-local session store file
├── logs/browsernerd.log          # Host-local server log file
└── projects/<repo-sha256-12>/
    └── secrets.env               # 0600 inert KEY=VALUE file for value_env secrets
```

- `secrets.env` is parsed strictly as inert `KEY=VALUE` lines (never executed via a shell).
- Primary `secrets.env` wins per key; `<repo>/.browsernerd/local.env` fills only keys missing from `secrets.env` and triggers a stderr hygiene warning whenever present.
- CLI outputs and `--dry-run --json` report secret **key names only** — never values.

## Trust Boundary

Privileged keys inside `<repo>/.browsernerd/config.yaml` (such as `browser.launch`, `browser.auto_start: true`, `browser.isolated_display`, `browser.debugger_url`, `security.allow_unsafe_javascript: true`, or paths escaping the workspace root) require `--trust-workspace-config`.

`bn_launcher.py` appends `--trust-workspace-config` **only** when the file's SHA-256 matches an entry approved out-of-band by a human:

```bash
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py trust --workspace /path/to/repo
python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py untrust --workspace /path/to/repo
```

Any subsequent edit to `.browsernerd/config.yaml` changes its hash, automatically revokes trust, and triggers a concise `SessionStart` drift notice.

## CLI Reference

All scripts support `--help` and `--json` (exit codes: `0` success, `1` domain check failure, `2` invocation/environment error):

| Script | Purpose |
|---|---|
| `scripts/bn_ctl.py` | `machine-init`, `project-init`, `doctor`, `trust`, `untrust`, `env-path`, `rebuild`, `status` |
| `scripts/bn_launcher.py` | Shared stdio MCP launcher (`--workspace-dir`, `--dry-run`, `--json`) |
| `scripts/hooks.py` | Lifecycle hook engine (`session-start`, `pre-tool-use`, `--selftest`) |
| `scripts/install_global.py` | Global installer (`--source-dir`, `--mode dev|portable`, `--no-build`, `--link-dir`) |

### Hook Safety Guarantees

Root `hooks.json` registers two native camelCase protojson hooks:
- `SessionStart`: Silent `{}` in subagent sessions and outside `.browsernerd/` workspaces; emits a concise `injectSteps` remediation notice on drift inside `.browsernerd/` repos.
- `PreToolUse` (`read_file|run_command`): Belt-and-suspenders denial for reading `secrets.env` or `.browsernerd/local.env` (allows `.browsernerd/local.env.example`) and for model-invoked `bn_ctl.py trust` / `--trust-workspace-config`. Always fails open (`{}` exit `0`) on malformed input or internal errors.

Run hook self-tests anytime:

```bash
python3 -B scripts/hooks.py --selftest --json
```
