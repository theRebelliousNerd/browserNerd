---
name: browsernerd-setup
description: "Bootstrap BrowserNERD on this machine, initialize per-project .browsernerd/ config, secrets.env, and repo-slugged workspace MCP stub, or run doctor and trust-hash checks. Don't use for writing app-specific QA test scripts or debugging unrelated build/API failures."
---

# BrowserNERD Setup & Readiness Workflow

Provision BrowserNERD once per machine and onboard any web-app repository using the **global plugin + workspace stub architecture**: one global plugin (`~/.gemini/config/plugins/browsernerd`) plus one 3-file repo-slugged workspace MCP stub (`.agents/plugins/browsernerd-<repo-slug>/`) per opted-in repo.

All commands below invoke the global control CLI (`BROWSERNERD_GLOBAL_PLUGIN_ROOT` overrides the plugin root; `BROWSERNERD_PLUGIN_DATA` overrides the default `~/.local/share/browsernerd` state root):

```bash
BN_CTL="${BROWSERNERD_GLOBAL_PLUGIN_ROOT:-$HOME/.gemini/config/plugins/browsernerd}/scripts/bn_ctl.py"
```

## Pre-Flight Check

Inspect current host and workspace state first so existing configs and secrets are never overwritten:

```bash
python3 -B "$BN_CTL" status --workspace <abs-workspace-path> --json
```

*(Outside a repository, skip `status --workspace` and start at Workflow 1.)*

---

## Workflow 1: Cold-Start Machine Bootstrap

Run once per workstation (or after display-tooling changes) to write an ultra-thin `<data-dir>/machine.yaml`.

1. **Initialize host config:**
   ```bash
   python3 -B "$BN_CTL" machine-init --json
   ```
   - On **Linux with `Xvfb` + `openbox` on `PATH`**, `machine-init` defaults to paired `browser.isolated_display: true` + `browser.headless: false` (private X display, never the user's desktop). Pass `--no-isolated-display` to keep `machine.yaml` display-neutral.
   - On non-Linux hosts or Linux without `Xvfb`/`openbox`, `machine-init` stays display-neutral (`browser.auto_start: false`).
   - Use `--force` only to regenerate `machine.yaml`. Never put `docker`, `logs`, `specs`, `mangle`, `recorder`, or `security.writable_roots` in `machine.yaml` (see [config-and-trust-boundary.md](references/config-and-trust-boundary.md)).
2. **Gate 1 — Verify host readiness:**
   ```bash
   python3 -B "$BN_CTL" doctor --no-workspace --json
   ```
   - **Pass:** returns `status: "ok"` (exit `0`) when the binary, `machine.yaml`, display backend, and Mangle engine are healthy, surfacing `credentials_note` explaining that `BROWSERNERD_TEST_PASSWORD` is configured per project in Workflow 3 (`binary.stale` absent, `config.overrides` empty, `config.display_backend.available: true` when `isolated_display` is `true`).
   - **Fail:** if `binary.stale` appears in a dev-linked install, run `python3 -B "$BN_CTL" rebuild --json`; for other failures triage via [secrets-and-fixtures.md](references/secrets-and-fixtures.md).

---

## Workflow 2: Idempotent Per-Project Onboarding

Provision `.browsernerd/`, `0600` out-of-workspace `secrets.env`, and the 3-file workspace MCP stub without clobbering existing project files.

1. **Scaffold the repo (idempotent):**
   ```bash
   python3 -B "$BN_CTL" project-init --workspace <abs-workspace-path> --json
   ```
   - Pass `--slug <kebab-name>` (`<= 11` chars) if another open repo in a multi-root workspace shares the same folder basename.
   - `project-init` runs `browsernerd --init-workspace` **only** if `.browsernerd/config.yaml` is absent, appends `local.env` to `.browsernerd/.gitignore` (never edits root `.gitignore`), creates `.browsernerd/local.env.example` and `0600` `<data-dir>/projects/<repo-id>/secrets.env` if absent, and writes `.agents/plugins/browsernerd-<repo-slug>/` (`plugin.json`, `mcp_config.json`, `scripts/launch.py`).
2. **Tailor `.browsernerd/config.yaml` safely (optional):**
   - Start from [workspace-config.example.yaml](examples/workspace-config.example.yaml).
   - Keep all paths workspace-relative (no `..` escapes) and omit privileged host keys (`browser.launch`, `browser.auto_start: true`, `browser.isolated_display`, `browser.debugger_url`, `security.allow_unsafe_javascript: true`) so the workspace stays untrusted-safe.
3. **Gate 2 — Stub dry-run & workspace doctor:**
   ```bash
   python3 -B <abs-workspace-path>/.agents/plugins/browsernerd-<repo-slug>/scripts/launch.py --dry-run --json
   python3 -B "$BN_CTL" doctor --workspace <abs-workspace-path> --json
   ```
   - **Pass:** `launch.py --dry-run --json` exits `0` with an absolute `workspace_dir` (never `"."`) and secret **key names only**; `doctor` reports `workspace_ready: true` with zero `schema_error`, zero `config.overrides`, and zero untrusted-authority errors. Before Workflow 3 populates secrets, `doctor --workspace` returns `status: "needs_secrets"` (exit `1`) if login credentials are unset; it clears to `status: "ok"` (exit `0`) once Workflow 3 populates `secrets.env`.
   - When `agy` is installed, run `agy plugin validate --strict --json <abs-workspace-path>/.agents/plugins/browsernerd-<repo-slug>` against [stub-plugin-templates.md](resources/stub-plugin-templates.md).

---

## Workflow 3: Out-of-Workspace Secret Provisioning

Store test credentials outside the Git repo and inject them inertly when the MCP server spawns.

1. **Resolve the project secret path (key names only):**
   ```bash
   python3 -B "$BN_CTL" env-path --workspace <abs-workspace-path> --json
   ```
2. **Hard boundary:** **NEVER** read, `cat`, or print `<data-dir>/projects/<repo-id>/secrets.env` or `.browsernerd/local.env` (reading `.browsernerd/local.env.example` is allowed).
3. **Hand off to the human user:**
   - Provide the exact `secrets.env` path and missing key names (e.g., `BROWSERNERD_TEST_EMAIL`, `BROWSERNERD_TEST_PASSWORD`).
   - Instruct the user to populate `KEY=VALUE` lines in their own terminal/editor, preserve mode `0600`, and **reconnect/restart the workspace MCP server (`browsernerd-<repo-slug>_mcp`)** so `bn_launcher.py` injects updated env vars via `os.execve`.
4. **Gate 3 — Verify key presence:**
   - Re-run `python3 -B "$BN_CTL" doctor --workspace <abs-workspace-path> --json` after reconnect and confirm `status: "ok"` (exit `0`) with `credentials.unset` empty.

---

## Workflow 4: Out-of-Band Human Trust Escalation

Use only when `status` or `doctor` flags privileged keys in `.browsernerd/config.yaml`.

1. **Eliminate trust when possible:** Move host-level keys (`browser.isolated_display`, `browser.auto_start: true`, `browser.launch`, `browser.debugger_url`) into `<data-dir>/machine.yaml` and keep repo paths workspace-relative.
2. **Hard boundary:** **NEVER** execute `bn_ctl.py trust` or pass `--trust-workspace-config` as the model.
3. **Instruct the human user:**
   - List the exact `privileged_keys` from `status --json` and ask the user to audit `.browsernerd/config.yaml`.
   - Have the user run this in their own terminal and then **reconnect the workspace MCP server**:
     ```bash
     python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py trust --workspace <abs-workspace-path>
     ```
   - Note that trust is SHA-256 hash-pinned to `.browsernerd/config.yaml` and auto-revokes on any edit (`bn_ctl.py untrust --workspace <abs-workspace-path>` revokes manually).

---

## When to Deviate

- **Host already bootstrapped:** Skip Workflow 1 when `status --json` confirms a healthy `machine.yaml` and binary.
- **Headless-only or CI Linux host:** Run `machine-init --no-isolated-display` (add `--force` to strip `isolated_display` from an existing `machine.yaml`).
- **Multi-root basename collision:** Pass `--slug <unique-slug>` (`<= 11` chars) to `project-init`.
- **Stale dev binary (`binary.stale`):** Run `python3 -B "$BN_CTL" rebuild --json` and instruct the user to reconnect MCP. In `portable` mode, direct the user to reinstall via `install_global.py --source-dir <repo> --mode portable` (or `--mode dev`).
- **App-specific QA requests:** Once setup and `doctor` pass, yield app topology and test authoring to project-local QA skills.

---

## Done Contract

1. `<data-dir>/machine.yaml` is ultra-thin (zero project overrides) and `bn_ctl.py doctor --no-workspace --json` returns `status: "ok"` (exit `0`).
2. Onboarded repo has `.browsernerd/config.yaml`, `.browsernerd/local.env.example`, `0600` `<data-dir>/projects/<repo-id>/secrets.env`, and the 3-file `.agents/plugins/browsernerd-<repo-slug>/` stub.
3. `launch.py --dry-run --json` exits `0` with an absolute `workspace_dir` and zero secret values; `bn_ctl.py doctor --workspace <abs-path> --json` reports `status: "ok"` (exit `0`) after secrets are configured, or `workspace_ready: true` with `status: "needs_secrets"` (exit `1`) when pending human secret entry, human `trust`, or MCP reconnect is explicitly handed off.
4. Zero secret files were read or printed, and `bn_ctl.py trust` was never run by the model.

---

## Situational Router

| Situation | Resource |
|---|---|
| 3-layer config precedence, `validateWorkspaceAuthority` privileged keys, `ValidateDisplayIsolation()` paired-key invariant, unified state layout, or hash-pinned trust | [Config & Trust Boundary](references/config-and-trust-boundary.md) |
| `value_env` secret custody, inert `secrets.env` parsing, login fixture YAML, `.browsernerd/schemas/*.mg` starter rules, stale-binary rebuilds, or `-doctor` triage | [Secrets, Fixtures & Doctor Triage](references/secrets-and-fixtures.md) |
| Copying or reviewing a clean, app-independent, 100% untrusted-safe `.browsernerd/config.yaml` baseline | [Untrusted-Safe Workspace Config Example](examples/workspace-config.example.yaml) |
| Auditing or verifying the 3-file `.agents/plugins/browsernerd-<repo-slug>/` workspace stub and multi-root slugging rules | [Workspace Stub Plugin Templates](resources/stub-plugin-templates.md) |
