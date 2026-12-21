# Workspace Stub Plugin Templates

**Active Consumer:** Consumed by `SKILL.md` Workflow 2 (per-project onboarding audit and stub verification) when scaffolding or inspecting `<workspace>/.agents/plugins/browsernerd-<repo-slug>/` via `bn_ctl.py project-init`.
**Static Contract:** Read-only template specification for the global plugin + workspace stub architecture. A workspace stub contains **exactly 3 files** and **0** skills, **0** agents, **0** rules, and **0** hooks — keeping App, CLI, and IDE behavior identical and isolating one BrowserNERD MCP server per opted-in repository.

---

## 1. Directory Layout & Repo-Slug Rules

```text
<workspace>/.agents/plugins/browsernerd-<repo-slug>/
├── plugin.json
├── mcp_config.json
└── scripts/
    └── launch.py          # mode 0755, <= 45 lines stdlib Python
```

### Slug Normalization & Multi-Root Collision Guard
`bn_common.repo_slug(workspace_path, override)` normalizes `<repo-slug>` using these deterministic rules:
1. Start from `--slug <name>` if provided, otherwise the canonical workspace directory basename (`workspace_path.resolve().name`).
2. Lowercase ASCII; replace any run of non-`[a-z0-9]` characters with `-`; strip leading/trailing `-` (empty-slug fallback: `"workspace"`).
3. Enforce max length **`<= 11` characters**: if longer than 11 characters, truncate to a 6-char prefix (stripping any trailing `-`) and append `-<4-hex-sha256-of-canonical-workspace>` so the Antigravity MCP tool prefix `mcp_browsernerd-<repo-slug>_mcp_` stays **`<= 32` characters** and passes `agy plugin validate --strict` with zero warnings for any repository name length.
4. **Multi-root workspaces:** Never use an unslugged generic name such as `browsernerd-project`. If two open workspaces share the same folder basename (for example, `acme/webapp` and `beta/webapp`), pass `--slug acme-web` and `--slug beta-web` (`<= 11` chars) to `bn_ctl.py project-init` so their plugin names and MCP server IDs never collide.

---

## 2. File 1 — `plugin.json`

Replace `<REPO_SLUG>` with the normalized slug (`<= 11` chars, lowercase kebab-case):

```json
{
  "name": "browsernerd-<REPO_SLUG>",
  "displayName": "BrowserNERD (<REPO_SLUG>)",
  "version": "1.0.0",
  "description": "Workspace BrowserNERD MCP bridge for <REPO_SLUG>."
}
```

**Constraints:**
- `name` must match the containing directory name `browsernerd-<REPO_SLUG>` verbatim.
- `displayName` must not carry `"Plugin"`/`"MCP"` suffixes or `"Antigravity"`/`"Gemini"` prefixes.

---

## 3. File 2 — `mcp_config.json`

```json
{
  "mcpServers": {
    "mcp": {
      "command": "python3",
      "args": [
        "-B",
        "${PLUGIN_ROOT}/scripts/launch.py"
      ]
    }
  }
}
```

**Why this exact shape is required:**
- Using server key `"mcp"` produces the clean, non-stuttering Antigravity server ID `browsernerd-<REPO_SLUG>_mcp` with all 11 progressive BrowserNERD tools lazy-loaded by default.
- Never hardcode `"--workspace-dir", "."` in `mcp_config.json`; Antigravity clients may spawn stdio MCP processes from a non-workspace working directory.
- Never embed environment secrets inside `mcp_config.json`; `bn_launcher.py` injects them inertly from out-of-workspace `secrets.env`.

---

## 4. File 3 — `scripts/launch.py` (`0755`, `40` lines)

```python
#!/usr/bin/env python3
"""Workspace stub launcher for BrowserNERD MCP."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve()
    if len(here.parents) < 5 or here.parents[3].name != ".agents" or here.parents[2].name != "plugins":
        print(f"[browsernerd-stub] unexpected layout: {here}", file=sys.stderr)
        return 1
    workspace = here.parents[4]
    override = os.environ.get("BROWSERNERD_GLOBAL_PLUGIN_ROOT", "").strip()
    global_root = Path(override).expanduser() if override else (Path.home() / ".gemini" / "config" / "plugins" / "browsernerd")
    launcher = global_root / "scripts" / "bn_launcher.py"
    if launcher.is_file():
        os.execv(sys.executable, [sys.executable, "-B", str(launcher), "--workspace-dir", str(workspace), *sys.argv[1:]])

    binary = shutil.which("browsernerd")
    if binary:
        argv = [binary, "--workspace-dir", str(workspace), *sys.argv[1:]]
        if "--dry-run" in sys.argv[1:]:
            print(json.dumps({"mode": "fallback", "binary": binary, "workspace_dir": str(workspace), "argv": argv}, indent=2))
            return 0
        os.execv(binary, argv)

    print(
        f"[browsernerd-stub] global launcher not found at {launcher} and 'browsernerd' is not on PATH.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
```

---

## 5. Verification Checklist (Pass Criteria)

After `bn_ctl.py project-init` scaffolds the stub, verify all four checks pass:

| Check | Command | Required Outcome |
|---|---|---|
| Native manifest validation | `agy plugin validate --strict --json <ws>/.agents/plugins/browsernerd-<slug>` | Exit `0`, zero validation errors |
| Dry-run launcher delegation | `python3 -B <ws>/.agents/plugins/browsernerd-<slug>/scripts/launch.py --dry-run --json` | Exit `0`; JSON shows resolved `binary`, absolute `workspace_dir` (not `"."`), `trust_status`, and secret **key names only** (never values) |
| Stub minimalism | Inspect directory contents | Exactly 3 files (`plugin.json`, `mcp_config.json`, `scripts/launch.py`); `launch.py` is executable (`0755`) and `<= 45` lines |
| Git hygiene | `git status` | Stub files may be committed for team onboarding; `.browsernerd/data/` and `.browsernerd/local.env` stay ignored via `.browsernerd/.gitignore` |
