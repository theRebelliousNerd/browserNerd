# Changelog

All notable changes to the **BrowserNERD** plugin are documented in this file.

## [1.0.0] - 2026-12-20

### Added
- Global BrowserNERD plugin manifest (`plugin.json`), `README.md`, and high-contrast square SVG mark (`assets/logo.svg`).
- Global plugin + per-project workspace stub architecture: zero global MCP servers, zero custom subagents, and zero sidecars for minimal customization-pool footprint and App/CLI/IDE parity.
- Shared stdlib runtime core (`scripts/bn_common.py`) with unified `BROWSERNERD_PLUGIN_DATA` / `${XDG_DATA_HOME:-~/.local/share}/browsernerd` state resolution, canonical repo hashing/slugging (`mcp_browsernerd-<slug>_mcp_` <= 32 chars), inert `KEY=VALUE` env parsing, `validateWorkspaceAuthority`-aligned privileged-key scanning, binary resolution, and atomic `0600` trust-ledger storage.
- Management CLI (`scripts/bn_ctl.py`) with `--help` and `--json` across `machine-init`, `project-init`, `doctor`, `trust`, `untrust`, `env-path`, `rebuild`, and `status`.
- Shared stdio MCP launcher (`scripts/bn_launcher.py`) that loads `machine.yaml`, injects out-of-workspace `0600` `secrets.env` (with per-key `.browsernerd/local.env` hygiene-warning fallback), verifies SHA-256 trust pins before appending `--trust-workspace-config`, supports `--dry-run --json` without exposing secret values, and `os.execve`s `browsernerd`.
- Global installer (`scripts/install_global.py`) supporting `dev` (symlinked binary & plugin dir) and `portable` (copied binary & bundle) modes, plus Linux `Xvfb`/`openbox` isolated-display auto-detection with `--no-isolated-display` override.
- Root camelCase protojson lifecycle hooks (`hooks.json` + `scripts/hooks.py`) with `SessionStart` fast `.browsernerd/` drift detection (subagent-silent, no-op outside `.browsernerd/`), `PreToolUse` belt-and-suspenders guards for `secrets.env`/`.browsernerd/local.env` and model-invoked trust escalation, fail-open exit-0 handling, and built-in `--selftest --json`.
- `/browsernerd-setup` onboarding skill and two scoped rules (`browsernerd-workspace.md` and `browsernerd-qa-discipline.md`).
