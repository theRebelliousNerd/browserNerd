# Secrets Custody, `value_env` Fixtures, Mangle Rules & `-doctor` Triage

**Load when:** configuring login credentials for `browser-test` fixtures, authoring `.browsernerd/local.env.example` or `.browsernerd/schemas/*.mg` project rules, or diagnosing a degraded `bn_ctl.py doctor` / `browsernerd -doctor` report.
**Does not cover:** 3-layer config precedence, `validateWorkspaceAuthority`, isolated display rules, or hash-pinned workspace trust (see [config-and-trust-boundary.md](config-and-trust-boundary.md)), or workspace MCP stub templates (see [stub-plugin-templates.md](../resources/stub-plugin-templates.md)).

---

## 1. Out-of-Workspace Secret Custody

BrowserNERD keeps test credentials outside the Git repository so secrets never leak into commits, Docker build contexts, or repo-indexing tools.

### Primary Store: `<data-dir>/projects/<repo-id>/secrets.env` (`0600`)
- Located under the unified host-local state directory defined in [config-and-trust-boundary.md](config-and-trust-boundary.md#4-unified-state-layout--split-brain-prevention).
- Created with mode `0600` (owner read/write only) by `bn_ctl.py project-init`. If permissions widen (`mode & 0o077 != 0`), `bn_launcher.py` warns on stderr; tighten with `chmod 600 <path>`.
- Discover the exact file path and which variable **names** are populated without exposing values:
  ```bash
  python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py env-path --workspace <abs-path> --json
  ```

### Inert `KEY=VALUE` Parsing Contract
`bn_launcher.py` and `bn_ctl.py` parse `secrets.env` with a pure-Python inert parser (`bn_common.parse_env_file`) — **never** via shell `source`:
- Ignores blank lines and `#` full-line comments.
- Accepts optional leading `export ` prefix and strips one matched pair of outer single or double quotes (`KEY="value"` or `KEY='value'`).
- **No shell expansion:** `$(...)`, backticks, and `$VAR` are treated as literal characters so malformed secret files cannot execute code.
- **Environment merge rule:** Existing **non-empty** process environment variables are preserved, while empty (`""`) parent environment variables do **not** shadow values loaded from `secrets.env` before `os.execve` into `browsernerd`.

### Fallback `.browsernerd/local.env` & Committed `.browsernerd/local.env.example`
- **Committed template (`.browsernerd/local.env.example`):** Contains **variable names and placeholder comments only** (never real passwords). `SessionStart` hooks and `bn_ctl.py status` read its key names to report missing secrets before a test run fails.
- **Per-key fallback file (`.browsernerd/local.env`):** `bn_launcher.py` uses **per-key fallback** from primary `secrets.env` to `.browsernerd/local.env`: keys defined in `secrets.env` take precedence, and any missing key falls back to `.browsernerd/local.env`, emitting a stderr hygiene warning whenever `.browsernerd/local.env` is read and urging migration to `secrets.env`. `project-init` appends `local.env` to `.browsernerd/.gitignore` (never touching root `.gitignore`).
- **Hard Agent Boundary:** Agents must **never** read, print, or `cat` `secrets.env` or `.browsernerd/local.env` (enforced by `PreToolUse` on `read_file` and `run_command`; `.browsernerd/local.env.example` remains readable). Only the human user edits secret values directly.

---

## 2. `value_env` Indirection Mechanics

BrowserNERD's `value_env` design keeps credentials out of YAML fixtures, prompt history, and MCP tool outputs (`internal/mcp/act_ops.go`, `test_tools.go`, `progressive_act.go`):

1. **Resolved only by `browser-test`:** Direct `browser-act` calls reject `value_env` with `"value_env is resolved only by browser-test; run this step in a browser-test fixture"`. Always run credentialed logins through a `browser-test` fixture.
2. **Pre-replay validation (fail-fast before step 0):** Before executing the first operation, `browser-test` validates every `value_env` key in the fixture. If any referenced variable is unset or empty, the run fails immediately instead of submitting a blank password that looks like an auth failure.
3. **Zero-echo result scrubbing:** Resolved secret strings are passed to Rod typing actions in memory and stripped from every MCP tool result via `scrubSecrets` before returning to the model.
4. **Mandatory MCP reconnect after edits:** `bn_launcher.py` reads `secrets.env` once when spawning `browsernerd` via `os.execve`. After the user adds or rotates a secret in `secrets.env`, they **must reconnect/restart the workspace MCP server** (`browsernerd-<repo-slug>_mcp`) so the running process receives the new environment.

### Canonical App-Independent Login Fixture (`.browsernerd/fixtures/login.yaml`)
```yaml
name: login reaches dashboard without new failures
session_id: replace-at-runtime
operations:
  - type: interact
    action: type
    ref: email
    value_env: BROWSERNERD_TEST_EMAIL
  - type: interact
    action: type
    ref: password
    value_env: BROWSERNERD_TEST_PASSWORD
    submit: true
  - type: await_stable
    timeout_ms: 15000
assertions:
  - name: dashboard is current
    query: 'dashboard_url(S) :- current_url(S, U), :string:contains(U, "/dashboard")'
    expect: present
    scope: fresh
  - name: no new visible errors
    query: user_visible_error(S, E, K, T)
    expect: absent
    scope: fresh
  - name: no new failed requests
    query: failed_request(S, R, U, St)
    expect: absent
    scope: fresh
```

Corresponding committed `.browsernerd/local.env.example`:
```dotenv
# Copy keys to the out-of-workspace secrets.env path reported by `bn_ctl.py env-path`.
# Never commit real values to this file.
BROWSERNERD_TEST_EMAIL=
BROWSERNERD_TEST_PASSWORD=
```

*(Note: `browsernerd -doctor` checks `BROWSERNERD_TEST_PASSWORD` by default and marks `status: "degraded"` if unset; add any additional fixture variable names to `.browsernerd/local.env.example` so `bn_ctl.py status` checks them too.)*

---

## 3. Project Mangle (`.mg`) Starter Rules

BrowserNERD compiles its core Mangle schema (`builtin:` modules) directly into the binary.

### Auto-Loading & Redeclaration Rules (`internal/config/config.go`)
- Placing one or more `.mg` files inside `.browsernerd/schemas/` automatically loads them **on top of** the built-in schema (`dirHasSchemaModules`), even if `mangle.schema_path` is omitted from `.browsernerd/config.yaml`.
- **Allowed:** Adding new derived predicates (with their own `Decl`) or adding new rule clauses to existing built-in predicates (such as `current_url`, `net_http_error`, `error_toast`, `console_event`).
- **Forbidden:** Redeclaring (`Decl`) a built-in predicate name inside a project `.mg` file — Mangle fails schema compilation at startup and `-doctor` reports `schema_error`.
- **Avoid `mangle.disable_builtin_rules: true`:** Dropping the built-in schema causes browser capture to emit facts with no declarations or rules attached.

### Starter Project Module (`.browsernerd/schemas/app_invariants.mg`)
```mangle
# Project-specific invariants layered on top of BrowserNERD built-in facts.
# Do NOT redeclare built-in predicates (current_url, net_http_error, error_toast, etc.).

Decl auth_redirect_loop(SessionId, Url).
auth_redirect_loop(S, U) :-
    current_url(S, U),
    :string:contains(U, "/login"),
    net_http_error(S, _, _, 401, _, _).

Decl api_server_fault(SessionId, ReqId, Url, Status).
api_server_fault(S, Id, U, St) :-
    net_http_error(S, Id, U, St, _, _),
    :string:contains(U, "/api/"),
    St >= 500.
```

Validate any new `.mg` module immediately without launching Chrome by running `bn_ctl.py doctor --workspace <abs-path> --json` — `-doctor` compiles the full merged Mangle program for real and surfaces syntax or redeclaration errors in `schema_error`.

---

## 4. `-doctor` Diagnostics & Stale-Binary Triage

`bn_ctl.py doctor` invokes `browsernerd -doctor` with the exact same `--config machine.yaml`, `--workspace-dir`, inert `secrets.env` environment, and hash-verified `--trust-workspace-config` that `bn_launcher.py` uses at runtime.

### Interpreting `bn_ctl.py doctor` Statuses
Because raw `browsernerd -doctor` unconditionally checks `BROWSERNERD_TEST_PASSWORD` (even with `--no-workspace`), `bn_ctl.py doctor` classifies credential-only warnings cleanly:
- **`doctor --no-workspace --json`:** returns `status: "ok"` (exit `0`) when binary, `machine.yaml`, display backend, and Mangle engine are healthy, attaching `credentials_note` explaining that `BROWSERNERD_TEST_PASSWORD` is configured per project.
- **`doctor --workspace <abs-path> --json` (before secrets are populated):** returns `workspace_ready: true` and `status: "needs_secrets"` (exit `1`) when workspace config, stub, and engine are healthy but login credentials are still unset; once `secrets.env` is populated and MCP is reconnected, it clears to `status: "ok"` (exit `0`).

| Doctor JSON Signal (`report` field) | Root Cause | Exact Remediation |
|---|---|---|
| `credentials.unset` includes `BROWSERNERD_TEST_PASSWORD` (or fixture key missing in `status`) | Secret key is missing or empty in `secrets.env`, or MCP server was not reconnected after editing | Run `bn_ctl.py env-path --workspace <ws>`, have user populate `secrets.env` (`0600`), then reconnect the workspace MCP server |
| `binary.stale` is present | In `dev` install mode, Go or `.mg` source files in the BrowserNERD repo are newer than the compiled binary (detected via symlinked `/proc/self/exe`) | Run `bn_ctl.py rebuild` (invokes `go run ./cmd/rebuild` in the source repo), then reconnect the workspace MCP server |
| `config.overrides` is non-empty | `machine.yaml` contains a project key (e.g., `docker:`) that clobbered `.browsernerd/config.yaml` | Remove `docker`, `logs`, `specs`, `mangle`, `recorder`, and `security.writable_roots` from `<data-dir>/machine.yaml` (or regenerate with `bn_ctl.py machine-init --force`) |
| `config.display_backend.available: false` while `isolated_display: true` | `Xvfb` or `openbox` missing from `PATH` on Linux (or non-Linux host with stale `isolated_display: true`) | Install `xvfb` and `openbox` on Linux, OR rerun `bn_ctl.py machine-init --no-isolated-display --force` |
| `schema_error` is non-empty | Syntax error or duplicate `Decl` of a built-in predicate in `.browsernerd/schemas/*.mg` | Fix the `.mg` file named in `schema_error` and re-run `bn_ctl.py doctor` |
| `paths.writable_root_*` says `parent missing` or `not a directory` | Configured relative path in `.browsernerd/config.yaml` has a nonexistent parent directory | Create the parent directory inside the repo (e.g., `.browsernerd/data/`) or align `security.writable_roots` with [workspace-config.example.yaml](../examples/workspace-config.example.yaml) |
| `logs.complete: false` | Docker daemon unreachable, container not running, or configured `logs.files[].path` unreadable | Start the app's Docker containers / backend process, or verify `logs.files[].path` exists inside the workspace |
| Startup error: `workspace config ... is not trusted` | `.browsernerd/config.yaml` contains a privileged key or external path and hash is not in `trusted-workspaces.json` | Move host keys (`isolated_display`, `auto_start`, `launch`) to `machine.yaml`; if genuinely required in repo config, instruct the human user to run `bn_ctl.py trust --workspace <ws>` in their own terminal and reconnect MCP |

### Rebuilding in `dev` vs. `portable` Install Mode
- **`dev` mode** (`${PLUGIN_ROOT}/bin/browsernerd` is a symlink to `<repo>/mcp-server/bin/browsernerd`): `bn_ctl.py rebuild` follows the symlink to `go.mod` and runs `go run ./cmd/rebuild`. Always reconnect the workspace MCP server afterward so the new binary takes effect.
- **`portable` mode** (`bin/browsernerd` is a copied binary with no linked source checkout): `bn_ctl.py rebuild` reports portable mode and instructs reinstalling with `install_global.py --source-dir <repo> --mode portable` (or switching to `--mode dev`).
