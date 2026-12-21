---
trigger: glob
globs: ".browsernerd/**, .agents/plugins/browsernerd-*/**"
description: "Invariants for editing .browsernerd/ configs, Mangle .mg schemas, fixtures, and repo-slugged browsernerd workspace MCP stubs; enforces validateWorkspaceAuthority and value_env secret hygiene. Don't apply to unrelated YAML/JSON configs."
---

# BrowserNERD Workspace & Stub Invariants

Non-negotiable laws for `.browsernerd/` files, `machine.yaml`, `.mg` schemas, and workspace MCP stubs. Route setup procedures to `/browsernerd-setup` (`bn_ctl.py`).

## 1. `validateWorkspaceAuthority` (`.browsernerd/config.yaml`)
- **Keep repo configs untrusted-safe:** Limit `.browsernerd/config.yaml` to repo-local relative paths and safe keys (`docker`, `logs`, `specs`, `mangle`, `recorder`, `browser.headless`, `browser.repo_trace`, `security.extra_sensitive_keys`).
- **Privileged keys need human trust:** Never add `browser.launch`, `browser.auto_start: true`, `browser.isolated_display`, `browser.debugger_url`, or `security.allow_unsafe_javascript: true` without explicit human approval.
- **Keep paths inside the workspace:** Paths in `server.log_file`, `browser.session_store`, `browser.repo_trace.root_dir`, `mangle.schema_path`, `recorder.trace_dir`, `security.writable_roots`, and `specs.sources.{roots,indexes}` must be relative and stay under the workspace root (no absolute paths or `..` escapes).
- **Out-of-band trust only:** Models never run `bn_ctl.py trust` or pass `--trust-workspace-config`; a human pins the SHA-256 directly.

## 2. `value_env` Secret Hygiene
- **Zero literal secrets:** Never place passwords, tokens, API keys, or cookies in `.browsernerd/`, fixtures, or `.mg` schemas; reference secrets solely via `value_env`.
- **Out-of-workspace custody:** Store values in `~/.local/share/browsernerd/projects/<repo-id>/secrets.env` (`0600`, inert `KEY=VALUE`, never sourced). Treat `.browsernerd/local.env` as a legacy fallback that must stay in `.browsernerd/.gitignore`; commit only key names in `.browsernerd/local.env.example`.

## 3. Workspace MCP Stub (`.agents/plugins/browsernerd-<repo-slug>/`)
- **Repo-slugged identity:** Name every stub `browsernerd-<repo-slug>` (`<= 11`-char kebab slug) with MCP server key `"mcp"` (`browsernerd-<repo-slug>_mcp`). Never use a fixed `browsernerd-project` name.
- **No `"--workspace-dir", "."`:** Resolve the workspace root via `Path(__file__).resolve().parents[4]` inside `scripts/launch.py` and delegate to global `bn_launcher.py`.

## 4. Host `machine.yaml` Thinness
- **Host-only keys:** Limit `~/.local/share/browsernerd/machine.yaml` to `server.log_file`, `browser.session_store`, `browser.auto_start: false`, and display defaults. Never add `docker`, `logs`, `specs`, `mangle`, `recorder`, `writable_roots`, or nonexistent `browser.bin_path`.
- **Paired display isolation:** On Linux with `Xvfb` + `openbox`, always pair `browser.isolated_display: true` with `browser.headless: false`, and never pair with `browser.debugger_url` or `--user-data-dir`/`--display`/`--headless` flags.

## 5. Mangle `.mg` Extensions
- **Extend rules, never built-in `Decl`s:** Author project rules in `.browsernerd/schemas/*.mg` against built-in predicates without redeclaring compiled-in `Decl`s; inspect `browser-mangle` `operation=schema` first.
