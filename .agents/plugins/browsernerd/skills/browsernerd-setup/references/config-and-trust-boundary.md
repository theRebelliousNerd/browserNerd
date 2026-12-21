# Configuration Precedence, Display Isolation & Trust Boundary

**Load when:** editing `.browsernerd/config.yaml` or `machine.yaml`, resolving an untrusted-workspace or display-isolation startup error, or deciding whether a setting belongs in host config versus repo config.
**Does not cover:** `value_env` secret custody, fixture YAML, Mangle `.mg` modules, or `-doctor` failure triage (see [secrets-and-fixtures.md](secrets-and-fixtures.md)), or workspace MCP stub scaffolding (see [stub-plugin-templates.md](../resources/stub-plugin-templates.md)).

---

## 1. Three-Layer Configuration Precedence

BrowserNERD merges configuration strictly from lowest to highest precedence (`internal/config/config.go`, `LoadWithWorkspace`):

```text
DefaultConfig()  <  .browsernerd/config.yaml  <  --config machine.yaml  <  CLI flags
   (built-in)           (Layer 1: project)           (Layer 2: host)       (Layer 3)
```

### Per-Layer Relative Path Anchoring
Relative paths are anchored once per layer (`resolveRelativePaths`):
- **Layer 1 (`.browsernerd/config.yaml`):** relative paths anchor to the workspace root (the parent directory of `.browsernerd/`).
- **Layer 2 (`--config machine.yaml`):** relative paths anchor to the directory containing `machine.yaml` — never to the MCP client's arbitrary working directory.
- Fields already resolved to absolute paths by Layer 1 survive Layer 2 untouched unless Layer 2 explicitly redefines those same keys.

### Why `machine.yaml` Must Remain Ultra-Thin
Because Layer 2 overrides Layer 1, putting project keys inside `machine.yaml` silently clobbers every workspace on the machine. BrowserNERD explicitly flags this for Docker (`dockerOverride`): if `machine.yaml` declares a `docker:` block—even `docker: { enabled: false }`—it disables workspace Docker log correlation and adds a failure to `-doctor`'s `config.overrides` and `problems` arrays.

**Allowed keys in `machine.yaml` (host-only):**
- `server.log_file`: `<data-dir>/logs/browsernerd.log`
- `browser.session_store`: `<data-dir>/sessions/sessions.json`
- `browser.auto_start`: `false` (prevents idle Chrome launches before a session is requested)
- `browser.isolated_display: true` paired with `browser.headless: false` (Linux only when `Xvfb` + `openbox` are verified; see Section 3)

**Forbidden keys in `machine.yaml` (always belong in `.browsernerd/config.yaml` or defaults):**
`docker`, `logs`, `specs`, `mangle`, `recorder`, `security.writable_roots`, and nonexistent keys such as `browser.bin_path`.

---

## 2. Workspace Authority Boundary (`validateWorkspaceAuthority`)

Any repository can ship a `.browsernerd/config.yaml`. Before unmarshaling it into active runtime settings, BrowserNERD runs `validateWorkspaceAuthority` (`internal/config/config.go`) and `confineWorkspaceLogs` (`internal/config/logs.go`). Unless `--trust-workspace-config` is passed, **any** privileged key or workspace-escaping path aborts startup immediately.

### Untrusted-Safe vs. Privileged Key Matrix

| Config Key / Field | Untrusted Workspace (Default) | Privileged (Requires Trust Hash) | Exact Enforcement Rule |
|---|---|---|---|
| `browser.launch` | Must be omitted or empty `[]` | Non-empty command array | Prevents arbitrary command execution from an untrusted repo |
| `browser.auto_start` | Must be omitted or `false` | `true` | Prevents background browser launch on server startup |
| `browser.isolated_display` | **Must be omitted entirely** | Any explicit value (`true` OR `false`) | `doc.Browser.IsolatedDisplay != nil` rejects even `false` in untrusted config; keep in `machine.yaml` |
| `browser.debugger_url` | Must be omitted or empty `""` | Non-empty WebSocket/HTTP URL | Prevents attaching to a developer's personal Chrome profile |
| `security.allow_unsafe_javascript` | Must be omitted or `false` | `true` | Blocks arbitrary page-context JS that can exfiltrate cookies/tokens |
| `server.log_file` | Relative path inside workspace | Absolute path or `..` escape | Checked by `workspacePathAllowed` |
| `browser.session_store` | Relative path inside workspace | Absolute path or `..` escape | Checked by `workspacePathAllowed` |
| `browser.repo_trace.root_dir` | Relative path inside workspace (e.g. `.`) | Absolute path or `..` escape | Checked by `workspacePathAllowed` |
| `mangle.schema_path` | Relative path inside workspace | Absolute path or `..` escape | Checked by `workspacePathAllowed` |
| `recorder.trace_dir` | Relative path inside workspace | Absolute path or `..` escape | Checked by `workspacePathAllowed` |
| `security.writable_roots[]` | Every entry relative & inside workspace | Any absolute or escaping entry | Confines screenshot/trace writes to repo data dir |
| `specs.sources[].roots[]` & `indexes[]` | Every entry relative & inside workspace | Any absolute or escaping entry | Prevents indexing host files outside the repo |
| `logs.files[].path` | Inside workspace **including symlinks** | Outside workspace or symlink escape | Checked by `confineWorkspaceLogs` after symlink resolution |

**Safe workspace-only keys** (never require trust when paths stay inside the repo): `docker.*`, `logs.log_window` / `max_read_bytes` / `max_entries`, `mangle.fact_buffer_limit` & limits, `specs.enabled` & limits, `browser.headless`, `browser.viewport_width`, `browser.viewport_height`, `browser.dialog_policy`, `browser.repo_trace.*`, `recorder.enabled` / `max_rotated_files`, `security.redact_sensitive_data`, `security.extra_sensitive_keys`.

For a ready-to-copy 100% untrusted-safe template, inspect [workspace-config.example.yaml](../examples/workspace-config.example.yaml).

---

## 3. Isolated Display Invariant (`ValidateDisplayIsolation`)

BrowserNERD's isolated display mode launches Chrome inside a private virtual X display (`Xvfb` + `openbox`) so headed browser runs never hijack the operator's desktop or leak focus. `ValidateDisplayIsolation()` (`internal/config/display.go`) enforces four strict invariants whenever `browser.isolated_display: true`:

1. **Linux only:** Fails immediately on non-Linux hosts (`runtime.GOOS != "linux"`).
2. **Paired headed key required:** `browser.headless` defaults to `true` when omitted (`IsHeadless()`), so setting `browser.isolated_display: true` **without** `browser.headless: false` fails validation.
3. **Managed browser only:** Incompatible with `browser.debugger_url`.
4. **No conflicting launch flags:** `browser.launch` must not pass `--user-data-dir`, `--display`, or `--headless` (isolated display owns profile, display, and headed mode).
5. **No desktop fallback:** If `Xvfb` or `openbox` is missing from `PATH`, BrowserNERD refuses to fall back to the user's desktop display and marks `-doctor` degraded.

### Machine-Init Default Behavior
When running `bn_ctl.py machine-init`:
- **On Linux with `Xvfb` + `openbox` on `PATH`:** defaults to writing the paired keys `browser.isolated_display: true` and `browser.headless: false` into `machine.yaml`.
- **Opt-out override:** pass `--no-isolated-display` to keep `machine.yaml` display-neutral (honoring each workspace's `browser.headless` or built-in headless default).
- **Non-Linux or missing `Xvfb`/`openbox`:** automatically writes display-neutral `machine.yaml` without error.

---

## 4. Unified State Layout & Split-Brain Prevention

Under the global plugin + workspace stub architecture, Antigravity exposes different `PLUGIN_DATA` paths to the global plugin (`hooks.py`), to each workspace stub (`browsernerd-<repo-slug>`), and no `PLUGIN_DATA` to human terminal invocations (`bn_ctl.py`). Reading raw `PLUGIN_DATA` directly would scatter `machine.yaml`, `trusted-workspaces.json`, and `secrets.env` across three incompatible roots.

All scripts (`bn_common.py`, `bn_ctl.py`, `bn_launcher.py`, `hooks.py`) therefore resolve one canonical host-local root (`0700`):
1. `BROWSERNERD_PLUGIN_DATA` environment variable (explicit override for isolated tests or custom setups), otherwise
2. `${XDG_DATA_HOME:-~/.local/share}/browsernerd`

```text
<data-dir>/                             # Default: ~/.local/share/browsernerd (0700)
├── machine.yaml                        # Host Layer 2 config (never committed)
├── trusted-workspaces.json             # 0600 hash-pinned trust ledger
├── sessions/
│   └── sessions.json                   # Host-local browser.session_store file
├── logs/
│   └── browsernerd.log                 # Host-local server.log_file
└── projects/
    └── <repo-sha256-12>/
        └── secrets.env                 # 0600 inert KEY=VALUE file (see secrets-and-fixtures.md)
```

`<repo-sha256-12>` is the first 12 lowercase hex characters of `SHA-256(canonical_workspace_path)` (resolved via `realpath`), isolating secrets per repository checkout without placing secret files inside any workspace tree.

---

## 5. Hash-Pinned Out-of-Band Trust Lifecycle

Most repositories never need workspace trust—keep host settings in `machine.yaml` and keep `.browsernerd/config.yaml` untrusted-safe. Trust is reserved for workspaces that genuinely require a privileged key in `.browsernerd/config.yaml` (for example, `security.allow_unsafe_javascript: true` or a repo-specific external path).

### Ledger Format (`<data-dir>/trusted-workspaces.json`, mode `0600`)
Each entry maps a canonical workspace path to the exact SHA-256 digest of its approved `.browsernerd/config.yaml`:

```json
{
  "/abs/path/to/repo": {
    "config_sha256": "<64-hex-sha256-of-.browsernerd/config.yaml>",
    "approved_at": "2026-01-15T12:00:00Z",
    "privileged_keys": ["security.allow_unsafe_javascript"]
  }
}
```

### Runtime Verification & Automatic Revocation
1. When the workspace MCP stub invokes `bn_launcher.py --workspace-dir <ws>`, the launcher computes the live SHA-256 of `<ws>/.browsernerd/config.yaml`.
2. `--trust-workspace-config` is appended to the `browsernerd` process arguments **only** when the live digest matches `trusted-workspaces.json` byte-for-byte.
3. If a `git pull` or edit changes even one byte of `.browsernerd/config.yaml`, the hash mismatches, trust is **automatically revoked** (the launcher omits `--trust-workspace-config`), `browsernerd` refuses privileged keys, and `SessionStart` / `bn_ctl.py status` reports trust drift.
4. To revoke trust manually at any time, run `bn_ctl.py untrust --workspace <ws>`.

### Why Trust Approval Must Stay Out-of-Band (Human-Only)
An autonomous agent must **never** self-approve workspace trust (`bn_ctl.py trust` or `--trust-workspace-config`):
- Doing so would allow a prompt-injected or untrusted repository to grant itself `browser.launch` command execution or `security.allow_unsafe_javascript: true`.
- The global `PreToolUse` hook denies model-initiated `bn_ctl.py trust` and `--trust-workspace-config` commands as belt-and-suspenders defense. Because Antigravity plugin hooks fail open on error/timeout, the real enforcement boundary is human execution in an out-of-band terminal combined with `bn_launcher.py`'s SHA-256 verification.
- After the human runs `bn_ctl.py trust --workspace <ws>` in their own terminal, they must **reconnect the workspace MCP server** so `bn_launcher.py` re-execs `browsernerd` with `--trust-workspace-config`.
