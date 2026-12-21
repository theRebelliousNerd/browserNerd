#!/usr/bin/env python3
"""Deterministic management CLI for the global BrowserNERD Antigravity 2.0 plugin.

Exit codes:
  0  Success (all checks passed)
  1  Domain check failed (e.g. doctor problems or untrusted/drifted config)
  2  Invocation, I/O, parse, or missing-dependency error
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# Ensure sibling bn_common is importable regardless of cwd.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bn_common as bn  # noqa: E402

LOCAL_ENV_EXAMPLE = """# BrowserNERD value_env key template (safe to commit — NEVER put real secrets here).
# Copy keys into your out-of-workspace secrets.env shown by:
#   python3 -B ~/.gemini/config/plugins/browsernerd/scripts/bn_ctl.py env-path --workspace .
#
# Example keys referenced via value_env in .browsernerd/fixtures/*.yaml:
# BROWSERNERD_TEST_EMAIL=
# BROWSERNERD_TEST_PASSWORD=
"""

FALLBACK_WORKSPACE_CONFIG = """# BrowserNERD project-level configuration (Layer 1 — untrusted by default).
# Host-local settings live in ~/.local/share/browsernerd/machine.yaml.
# Keep privileged keys (browser.launch, auto_start, isolated_display,
# debugger_url, allow_unsafe_javascript, external paths) out unless human-trusted.
#
# browser:
#   headless: true
"""

STUB_LAUNCH_PY = '''#!/usr/bin/env python3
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
'''


def _emit(payload: dict[str, Any], as_json: bool, text_lines: list[str] | None = None) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    if text_lines is not None:
        for line in text_lines:
            print(line)
        return
    print(json.dumps(payload, indent=2))


def _probe_version(binary: Path | None) -> dict[str, Any] | None:
    if binary is None:
        return None
    try:
        proc = subprocess.run(
            [str(binary), "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _render_machine_yaml(data_dir: Path, isolated_display: bool) -> str:
    log_file = data_dir / "logs" / "browsernerd.log"
    session_store = data_dir / "sessions" / "sessions.json"
    lines = [
        "# Host-local BrowserNERD machine configuration (Layer 2 — never commit).",
        "# Strictly omits project keys (docker, logs, specs, mangle, recorder, writable_roots).",
        "server:",
        f"  log_file: {json.dumps(str(log_file))}",
        "browser:",
        f"  session_store: {json.dumps(str(session_store))}",
        "  auto_start: false",
    ]
    if isolated_display:
        lines.extend(
            [
                "  isolated_display: true",
                "  headless: false",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def _cmd_machine_init(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    data_dir = bn.ensure_private_dir(bn.resolve_data_dir(), 0o700)
    logs_dir = bn.ensure_private_dir(data_dir / "logs", 0o700)
    sessions_dir = bn.ensure_private_dir(data_dir / "sessions", 0o700)
    bn.ensure_private_dir(data_dir / "projects", 0o700)

    display = bn.detect_display_tools()
    binary = bn.resolve_binary()
    version_info = _probe_version(binary)

    if args.isolated_display is True:
        if not display["isolated_display_available"]:
            missing = display["missing_display_deps"]
            msg = (
                "Cannot enable isolated_display: requires Linux with Xvfb and openbox on PATH"
                + (f" (missing: {', '.join(missing)})" if missing else f" (platform: {display['platform']})")
            )
            _emit(
                {"status": "error", "command": "machine-init", "error": msg, "display": display},
                as_json,
                [f"error: {msg}"],
            )
            return 2
        use_isolated = True
    elif args.isolated_display is False:
        use_isolated = False
    else:
        # Default on Linux when both Xvfb and openbox are available on PATH.
        use_isolated = bool(display["isolated_display_available"])

    cfg_path = bn.machine_config_path(data_dir)
    if cfg_path.exists() and not args.force:
        action = "kept"
        effective_isolated = bool(bn.read_machine_isolated_display(cfg_path))
    else:
        content = _render_machine_yaml(data_dir, use_isolated)
        bn.atomic_write_text(cfg_path, content, mode=0o600)
        action = "created" if not args.force else "written"
        effective_isolated = use_isolated

    payload = {
        "status": "ok",
        "command": "machine-init",
        "action": action,
        "data_dir": str(data_dir),
        "machine_yaml": str(cfg_path),
        "logs_dir": str(logs_dir),
        "sessions_dir": str(sessions_dir),
        "isolated_display_enabled": effective_isolated,
        "isolated_display_default_eligible": bool(display["isolated_display_available"]),
        "binary": str(binary) if binary else None,
        "version": version_info.get("version") if version_info else None,
        "display": display,
    }
    lines = [
        f"machine-init: {action} {cfg_path}",
        f"  data_dir: {data_dir}",
        f"  binary:   {binary or 'NOT FOUND'}",
        f"  display:  isolated_display={'true' if effective_isolated else 'false'} (chrome={display['chrome'] or 'NOT FOUND'})",
    ]
    _emit(payload, as_json, lines)
    return 0


def _ensure_local_env_gitignored(bn_dir: Path) -> bool:
    gitignore = bn_dir / ".gitignore"
    required = ("data/", "local.env")
    if gitignore.is_file():
        existing = gitignore.read_text(encoding="utf-8", errors="replace")
        entries = {line.strip().lstrip("/") for line in existing.splitlines() if line.strip() and not line.strip().startswith("#")}
        missing = [item for item in required if item not in entries and item.rstrip("/") not in entries]
        if not missing:
            return False
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        bn.atomic_write_text(gitignore, existing + sep + "\n".join(missing) + "\n", mode=0o644)
        return True
    bn.atomic_write_text(gitignore, "\n".join(required) + "\n", mode=0o644)
    return True


def _scaffold_stub(ws: Path, slug: str, force: bool) -> tuple[Path, str]:
    stub_dir = ws / ".agents" / "plugins" / bn.stub_dir_name(slug)
    plugin_json_path = stub_dir / "plugin.json"
    mcp_cfg_path = stub_dir / "mcp_config.json"
    launch_path = stub_dir / "scripts" / "launch.py"

    all_exist = plugin_json_path.is_file() and mcp_cfg_path.is_file() and launch_path.is_file()
    if all_exist and not force:
        return stub_dir, "kept"

    (stub_dir / "scripts").mkdir(parents=True, exist_ok=True)
    stub_name = bn.stub_dir_name(slug)
    plugin_manifest = {
        "name": stub_name,
        "displayName": f"BrowserNERD ({slug})",
        "version": "1.0.0",
        "description": f"Workspace BrowserNERD MCP bridge for {slug}.",
    }
    mcp_cfg = {
        "mcpServers": {
            "mcp": {
                "command": "python3",
                "args": ["-B", "${PLUGIN_ROOT}/scripts/launch.py"],
            }
        }
    }
    if force or not plugin_json_path.is_file():
        bn.atomic_write_json(plugin_json_path, plugin_manifest, mode=0o644)
    if force or not mcp_cfg_path.is_file():
        bn.atomic_write_json(mcp_cfg_path, mcp_cfg, mode=0o644)
    if force or not launch_path.is_file():
        bn.atomic_write_text(launch_path, STUB_LAUNCH_PY, mode=0o755)
    else:
        try:
            os.chmod(launch_path, 0o755)
        except OSError:
            pass
    return stub_dir, "written" if all_exist else "created"


def _cmd_project_init(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    ws_raw = args.workspace or os.getcwd()
    ws = bn.canonical_workspace(ws_raw)
    if not ws.is_dir():
        msg = f"workspace directory does not exist: {ws}"
        _emit({"status": "error", "command": "project-init", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    data_dir = bn.ensure_private_dir(bn.resolve_data_dir(), 0o700)
    rid = bn.repo_id(ws)
    existing_stubs = bn.find_all_workspace_stubs(ws)
    existing_stub = bn.find_workspace_stub(ws)
    if args.slug:
        slug = bn.repo_slug(ws, args.slug)
    elif existing_stub is not None:
        slug = existing_stub.name[len(f"{bn.GLOBAL_PLUGIN_NAME}-") :]
    else:
        slug = bn.repo_slug(ws)

    target_stub_name = bn.stub_dir_name(slug)
    stub_warnings: list[str] = []
    removed_stubs: list[str] = []
    for old_stub in existing_stubs:
        if old_stub.name != target_stub_name:
            if args.force_stub:
                shutil.rmtree(old_stub)
                removed_stubs.append(str(old_stub))
            else:
                stub_warnings.append(
                    f"existing stub directory {old_stub} uses a different slug than {target_stub_name}; "
                    "remove it or re-run with --force-stub to avoid duplicate stubs"
                )

    bn_dir = ws / ".browsernerd"
    cfg_path = bn_dir / "config.yaml"
    config_action = "kept"
    binary = bn.resolve_binary()

    if not cfg_path.is_file():
        if not bn_dir.exists() and binary is not None:
            proc = subprocess.run(
                [str(binary), "--init-workspace", "--workspace-dir", str(ws)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                msg = f"browsernerd --init-workspace failed: {(proc.stderr or proc.stdout).strip()}"
                _emit({"status": "error", "command": "project-init", "error": msg}, as_json, [f"error: {msg}"])
                return 2
            config_action = "created_via_binary"
        else:
            (bn_dir / "schemas").mkdir(parents=True, exist_ok=True)
            (bn_dir / "data").mkdir(parents=True, exist_ok=True)
            bn.atomic_write_text(cfg_path, FALLBACK_WORKSPACE_CONFIG, mode=0o644)
            config_action = "created_template"

    gitignore_updated = _ensure_local_env_gitignored(bn_dir)

    example_path = bn_dir / "local.env.example"
    example_action = "kept"
    if not example_path.is_file():
        bn.atomic_write_text(example_path, LOCAL_ENV_EXAMPLE, mode=0o644)
        example_action = "created"

    secrets_path = bn.secrets_env_path(ws, data_dir)
    secrets_action = "kept"
    bn.ensure_private_dir(secrets_path.parent, 0o700)
    if not secrets_path.is_file():
        header = (
            f"# Out-of-workspace secrets for {ws} (repo-id: {rid}).\n"
            "# Format: KEY=VALUE (parsed inertly — never executed by a shell).\n"
            "# Keep file mode 0600. Restart the workspace MCP server after edits.\n"
        )
        bn.atomic_write_text(secrets_path, header, mode=0o600)
        secrets_action = "created"

    stub_dir, stub_action = _scaffold_stub(ws, slug, bool(args.force_stub))
    mcp_prefix = f"{bn.stub_dir_name(slug)}_mcp"

    payload = {
        "status": "ok",
        "command": "project-init",
        "workspace": str(ws),
        "repo_id": rid,
        "repo_slug": slug,
        "mcp_prefix": mcp_prefix,
        "config_path": str(cfg_path),
        "config_action": config_action,
        "gitignore_updated": gitignore_updated,
        "local_env_example": str(example_path),
        "local_env_example_action": example_action,
        "secrets_path": str(secrets_path),
        "secrets_mode": bn.file_mode_octal(secrets_path),
        "secrets_action": secrets_action,
        "stub_dir": str(stub_dir),
        "stub_action": stub_action,
        "removed_stubs": removed_stubs,
        "warnings": stub_warnings,
    }
    lines = [
        f"project-init: ok ({ws})",
        f"  config:  {config_action} ({cfg_path})",
        f"  stub:    {stub_action} ({stub_dir}, mcp={mcp_prefix})",
        f"  secrets: {secrets_action} ({secrets_path}, mode={payload['secrets_mode']})",
    ]
    for w in stub_warnings:
        lines.append(f"  warning: {w}")
    _emit(payload, as_json, lines)
    return 0


def _cmd_trust(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    ws = bn.canonical_workspace(args.workspace or os.getcwd())
    cfg = ws / ".browsernerd" / "config.yaml"
    if not cfg.is_file():
        msg = f"missing workspace config: {cfg}"
        _emit({"status": "error", "command": "trust", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    digest = bn.config_sha256(cfg)
    priv_keys = bn.scan_privileged_keys(cfg, ws)
    approved_at = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ledger = bn.load_trust_ledger()
    ledger[str(ws)] = {
        "config_sha256": digest,
        "approved_at": approved_at,
        "privileged_keys": priv_keys,
    }
    ledger_path = bn.save_trust_ledger(ledger)
    payload = {
        "status": "ok",
        "command": "trust",
        "workspace": str(ws),
        "config_path": str(cfg),
        "config_sha256": digest,
        "approved_at": approved_at,
        "privileged_keys": priv_keys,
        "ledger_path": str(ledger_path),
    }
    lines = [
        f"trust: pinned {ws}",
        f"  sha256:          {digest}",
        f"  privileged_keys: {', '.join(priv_keys) if priv_keys else '(none)'}",
        f"  ledger:          {ledger_path}",
    ]
    _emit(payload, as_json, lines)
    return 0


def _cmd_untrust(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    ws = bn.canonical_workspace(args.workspace or os.getcwd())
    ledger = bn.load_trust_ledger()
    removed = ledger.pop(str(ws), None) is not None
    ledger_path = bn.save_trust_ledger(ledger) if removed else bn.trust_ledger_path()
    payload = {
        "status": "ok",
        "command": "untrust",
        "workspace": str(ws),
        "removed": removed,
        "ledger_path": str(ledger_path),
    }
    _emit(payload, as_json, [f"untrust: {'removed' if removed else 'not present'} ({ws})"])
    return 0


def _cmd_env_path(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    ws = bn.canonical_workspace(args.workspace or os.getcwd())
    if not ws.is_dir():
        msg = f"workspace directory does not exist: {ws}"
        _emit({"status": "error", "command": "env-path", "error": msg}, as_json, [f"error: {msg}"])
        return 2
    data_dir = bn.resolve_data_dir()
    primary = bn.secrets_env_path(ws, data_dir)
    fallback = bn.fallback_local_env_path(ws)
    loaded, source, warnings = bn.load_workspace_secrets(ws, data_dir)
    referenced = bn.discover_value_env_keys(ws)
    present_keys = sorted(loaded.keys())
    missing_keys = sorted(k for k in referenced if k not in loaded or loaded[k] == "")
    payload = {
        "status": "ok",
        "command": "env-path",
        "workspace": str(ws),
        "repo_id": bn.repo_id(ws),
        "secrets_path": str(primary),
        "exists": primary.is_file(),
        "mode": bn.file_mode_octal(primary),
        "active_source": source,
        "fallback_path": str(fallback),
        "fallback_exists": fallback.is_file(),
        "present_keys": present_keys,
        "referenced_keys": referenced,
        "missing_keys": missing_keys,
        "warnings": warnings,
    }
    lines = [
        str(primary),
        f"  exists:          {payload['exists']} (mode={payload['mode'] or 'n/a'})",
        f"  present_keys:    {', '.join(present_keys) if present_keys else '(none)'}",
        f"  missing_keys:    {', '.join(missing_keys) if missing_keys else '(none)'}",
    ]
    for w in warnings:
        lines.append(f"  warning:         {w}")
    _emit(payload, as_json, lines)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    binary = bn.resolve_binary()
    if binary is None:
        msg = "browsernerd binary not found; run install_global.py or add browsernerd to PATH"
        _emit({"status": "error", "command": "doctor", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    data_dir = bn.resolve_data_dir()
    machine_cfg = bn.machine_config_path(data_dir)
    cmd: list[str] = [str(binary), "-doctor"]
    if machine_cfg.is_file():
        cmd.extend(["--config", str(machine_cfg)])

    env = os.environ.copy()
    host_issues: list[str] = []
    warnings: list[str] = []
    ws_info: dict[str, Any] | None = None

    if args.no_workspace:
        cmd.append("--no-workspace")
    else:
        ws = bn.canonical_workspace(args.workspace or os.getcwd())
        if not ws.is_dir():
            msg = f"workspace directory does not exist: {ws}"
            _emit({"status": "error", "command": "doctor", "error": msg}, as_json, [f"error: {msg}"])
            return 2
        cmd.extend(["--workspace-dir", str(ws)])
        cfg = ws / ".browsernerd" / "config.yaml"
        priv_keys = bn.scan_privileged_keys(cfg, ws) if cfg.is_file() else []
        trusted, trust_status, _entry = bn.is_workspace_trusted(ws, data_dir)
        if trusted:
            cmd.append("--trust-workspace-config")
        elif priv_keys:
            if trust_status == "drift":
                host_issues.append(
                    f"workspace config hash drifted since last approval; re-run: bn_ctl.py trust --workspace {ws}"
                )
            else:
                host_issues.append(
                    f"workspace config has privileged keys ({', '.join(priv_keys)}) without trust pin"
                )
        loaded, source, sec_warnings = bn.load_workspace_secrets(ws, data_dir)
        warnings.extend(sec_warnings)
        for k, v in loaded.items():
            if not env.get(k):
                env[k] = v
        referenced = bn.discover_value_env_keys(ws)
        missing_keys = sorted(k for k in referenced if k not in loaded or loaded[k] == "")
        stub = bn.find_workspace_stub(ws)
        if cfg.is_file() and stub is None:
            warnings.append(
                f"workspace stub missing under {ws / '.agents' / 'plugins'}; run: bn_ctl.py project-init --workspace {ws}"
            )
        ws_info = {
            "workspace": str(ws),
            "repo_id": bn.repo_id(ws),
            "config_exists": cfg.is_file(),
            "stub_dir": str(stub) if stub else None,
            "trust_status": trust_status,
            "privileged_keys": priv_keys,
            "secrets_source": source,
            "present_keys": sorted(loaded.keys()),
            "missing_keys": missing_keys,
        }

    try:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired:
        msg = "browsernerd -doctor timed out after 20s"
        _emit({"status": "error", "command": "doctor", "error": msg}, as_json, [f"error: {msg}"])
        return 2
    except OSError as exc:
        msg = f"failed to run browsernerd -doctor: {exc}"
        _emit({"status": "error", "command": "doctor", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    bn_report: dict[str, Any] | None = None
    parse_error: str | None = None
    stdout_text = proc.stdout.strip()
    if stdout_text:
        try:
            parsed = json.loads(stdout_text)
            if isinstance(parsed, dict):
                bn_report = parsed
            else:
                parse_error = "browsernerd -doctor did not return a JSON object"
        except json.JSONDecodeError as exc:
            parse_error = f"failed to parse browsernerd -doctor JSON: {exc}"
    else:
        parse_error = f"browsernerd -doctor produced empty stdout (stderr: {proc.stderr.strip()[:200]})"

    if parse_error and proc.returncode != 0 and bn_report is None:
        # Still treat as domain/env failure with transparent diagnostics.
        payload = {
            "status": "error",
            "command": "doctor",
            "binary": str(binary),
            "machine_yaml": str(machine_cfg) if machine_cfg.is_file() else None,
            "binary_exit_code": proc.returncode,
            "error": parse_error,
            "stderr": proc.stderr.strip()[:500],
            "host_issues": host_issues,
            "warnings": warnings,
            "workspace": ws_info,
        }
        lines = [f"doctor: error ({parse_error})"]
        if proc.stderr.strip():
            lines.append(f"  stderr: {proc.stderr.strip()[:300]}")
        _emit(payload, as_json, lines)
        return 2

    raw_problems = (bn_report.get("problems") or []) if bn_report else []
    cred_problems = [p for p in raw_problems if isinstance(p, str) and ("is unset in the server's environment" in p.lower() or "value_env" in p.lower())]
    non_cred_problems = [p for p in raw_problems if p not in cred_problems]
    engine_ready = bool((bn_report or {}).get("engine", {}).get("ready")) if bn_report else False
    bn_unset = list((bn_report or {}).get("credentials", {}).get("unset") or []) if bn_report else []

    credentials_note: str | None = None
    workspace_ready: bool | None = None
    credentials_ready: bool | None = None

    if args.no_workspace:
        healthy = len(host_issues) == 0 and parse_error is None and engine_ready and len(non_cred_problems) == 0
        status_label = "ok" if healthy else "failed"
        if healthy and (cred_problems or bn_unset):
            credentials_note = (
                "Per-project value_env credentials are not required in --no-workspace mode; "
                "configure them per repository via project-init + env-path."
            )
        exit_code = 0 if healthy else 1
    else:
        missing_keys = (ws_info or {}).get("missing_keys") or []
        workspace_ready = len(host_issues) == 0 and parse_error is None and engine_ready and len(non_cred_problems) == 0
        credentials_unset = bool(cred_problems) or bool(bn_unset) or bool(missing_keys)
        credentials_ready = not credentials_unset
        if workspace_ready and not credentials_unset and proc.returncode == 0:
            status_label = "ok"
            exit_code = 0
        elif workspace_ready and credentials_unset:
            status_label = "needs_secrets"
            exit_code = 0 if getattr(args, "allow_unset_secrets", False) else 1
        else:
            status_label = "failed"
            exit_code = 1

    payload = {
        "status": status_label,
        "command": "doctor",
        "data_dir": str(data_dir),
        "binary": str(binary),
        "machine_yaml": str(machine_cfg) if machine_cfg.is_file() else None,
        "binary_exit_code": proc.returncode,
        "host_issues": host_issues,
        "non_credential_problems": non_cred_problems,
        "warnings": warnings,
        "workspace": ws_info,
        "workspace_ready": workspace_ready,
        "credentials_ready": credentials_ready,
        "credentials_note": credentials_note,
        "browsernerd_report": bn_report,
    }
    if parse_error:
        payload["parse_error"] = parse_error

    lines = [
        f"doctor: {status_label}",
        f"  binary:       {binary} (exit={proc.returncode})",
        f"  machine.yaml: {machine_cfg if machine_cfg.is_file() else 'absent'}",
    ]
    if ws_info:
        lines.append(
            f"  workspace:    {ws_info['workspace']} (trust={ws_info['trust_status']}, stub={bool(ws_info['stub_dir'])}, ready={workspace_ready}, credentials_ready={credentials_ready})"
        )
    if credentials_note:
        lines.append(f"  note:         {credentials_note}")
    for issue in host_issues:
        lines.append(f"  issue:        {issue}")
    for p in non_cred_problems:
        lines.append(f"  problem:      {p}")
    for w in warnings:
        lines.append(f"  warning:      {w}")
    _emit(payload, as_json, lines)
    return exit_code


def _cmd_rebuild(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    binary = bn.resolve_binary()
    if binary is None:
        msg = "browsernerd binary not found; cannot locate source repository for rebuild"
        _emit({"status": "error", "command": "rebuild", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    resolved = binary.resolve()
    go_mod = resolved.parent.parent / "go.mod"
    if not go_mod.is_file():
        msg = (
            f"portable binary detected ({resolved}); no go.mod at {go_mod}. "
            "Rebuild from the browserNerd source repository using: cd mcp-server && go run ./cmd/rebuild"
        )
        _emit({"status": "error", "command": "rebuild", "mode": "portable", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    import shutil

    if not shutil.which("go"):
        msg = "go toolchain not found on PATH; cannot run go run ./cmd/rebuild"
        _emit({"status": "error", "command": "rebuild", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    try:
        proc = subprocess.run(
            ["go", "run", "./cmd/rebuild"],
            cwd=str(go_mod.parent),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        msg = "rebuild timed out after 120s"
        _emit({"status": "error", "command": "rebuild", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    ok = proc.returncode == 0
    payload = {
        "status": "ok" if ok else "failed",
        "command": "rebuild",
        "mcp_server_dir": str(go_mod.parent),
        "exit_code": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }
    lines = [
        f"rebuild: {'ok' if ok else 'failed'} (exit={proc.returncode})",
        f"  dir: {go_mod.parent}",
    ]
    if proc.stdout.strip():
        lines.append(proc.stdout.strip())
    if not ok and proc.stderr.strip():
        lines.append(proc.stderr.strip())
    _emit(payload, as_json, lines)
    return 0 if ok else 1


def _cmd_status(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    data_dir = bn.resolve_data_dir()
    machine_cfg = bn.machine_config_path(data_dir)
    binary = bn.resolve_binary()
    version_info = _probe_version(binary)
    display = bn.detect_display_tools()

    payload: dict[str, Any] = {
        "status": "ok",
        "command": "status",
        "data_dir": str(data_dir),
        "host_plugin_data_env": os.environ.get("PLUGIN_DATA") or None,
        "machine_yaml": str(machine_cfg),
        "machine_yaml_exists": machine_cfg.is_file(),
        "binary": str(binary) if binary else None,
        "version": version_info.get("version") if version_info else None,
        "display": display,
        "workspace": None,
    }

    lines = [
        "BrowserNERD status:",
        f"  data_dir:     {data_dir}",
        f"  machine.yaml: {'present' if machine_cfg.is_file() else 'absent'} ({machine_cfg})",
        f"  binary:       {binary or 'NOT FOUND'}"
        + (f" (v{version_info.get('version')})" if version_info and version_info.get("version") else ""),
    ]

    ws_target = args.workspace or os.getcwd()
    ws = bn.canonical_workspace(ws_target)
    cfg = ws / ".browsernerd" / "config.yaml"
    if args.workspace or cfg.is_file():
        stub = bn.find_workspace_stub(ws)
        slug = (
            stub.name[len(f"{bn.GLOBAL_PLUGIN_NAME}-") :]
            if stub is not None
            else bn.repo_slug(ws)
        )
        priv_keys = bn.scan_privileged_keys(cfg, ws) if cfg.is_file() else []
        _trusted, trust_status, _entry = bn.is_workspace_trusted(ws, data_dir)
        sec_path = bn.secrets_env_path(ws, data_dir)
        loaded, source, sec_warnings = bn.load_workspace_secrets(ws, data_dir)
        referenced = bn.discover_value_env_keys(ws)
        missing_keys = sorted(k for k in referenced if k not in loaded or loaded[k] == "")
        ws_payload = {
            "path": str(ws),
            "repo_id": bn.repo_id(ws),
            "repo_slug": slug,
            "config_exists": cfg.is_file(),
            "stub_dir": str(stub) if stub else None,
            "trust_status": trust_status,
            "privileged_keys": priv_keys,
            "secrets_path": str(sec_path),
            "secrets_mode": bn.file_mode_octal(sec_path),
            "secrets_source": source,
            "present_keys": sorted(loaded.keys()),
            "missing_keys": missing_keys,
            "warnings": sec_warnings,
        }
        payload["workspace"] = ws_payload
        lines.extend(
            [
                f"  workspace:    {ws} (repo_id={ws_payload['repo_id']}, slug={slug})",
                f"  stub:         {stub or 'MISSING'}",
                f"  trust:        {trust_status}"
                + (f" (privileged={', '.join(priv_keys)})" if priv_keys else ""),
                f"  secrets:      {sec_path} (mode={ws_payload['secrets_mode'] or 'absent'})",
                f"  keys present: {', '.join(ws_payload['present_keys']) if ws_payload['present_keys'] else '(none)'}",
                f"  keys missing: {', '.join(missing_keys) if missing_keys else '(none)'}",
            ]
        )

    _emit(payload, as_json, lines)
    return 0


def build_parser() -> argparse.ArgumentParser:
    json_parent = argparse.ArgumentParser(add_help=False)
    json_parent.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit structured JSON output.",
    )

    parser = argparse.ArgumentParser(
        prog="bn_ctl.py",
        description="Deterministic management CLI for the BrowserNERD global plugin.",
        parents=[json_parent],
        epilog=(
            "Exit codes: 0 ok, 1 domain check failed, 2 invocation/env error.\n"
            "Example: python3 -B scripts/bn_ctl.py doctor --no-workspace --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_mi = sub.add_parser(
        "machine-init",
        parents=[json_parent],
        help="Probe host binaries and write host-local machine.yaml.",
    )
    iso_grp = p_mi.add_mutually_exclusive_group()
    iso_grp.add_argument(
        "--isolated-display",
        dest="isolated_display",
        action="store_true",
        default=None,
        help="Enable paired isolated_display: true + headless: false (requires Linux Xvfb + openbox).",
    )
    iso_grp.add_argument(
        "--no-isolated-display",
        dest="isolated_display",
        action="store_false",
        default=None,
        help="Keep machine.yaml display-neutral even when Xvfb + openbox are installed.",
    )
    p_mi.add_argument("--force", action="store_true", help="Overwrite an existing machine.yaml.")
    p_mi.set_defaults(func=_cmd_machine_init)

    p_pi = sub.add_parser(
        "project-init",
        parents=[json_parent],
        help="Idempotently scaffold .browsernerd/, secrets.env, and repo-slugged workspace stub.",
    )
    p_pi.add_argument("--workspace", help="Workspace directory (defaults to cwd).")
    p_pi.add_argument("--slug", help="Override derived repo slug (kebab-case, <= 11 chars).")
    p_pi.add_argument("--force-stub", action="store_true", help="Overwrite existing workspace stub files and remove differently slugged stubs.")
    p_pi.set_defaults(func=_cmd_project_init)

    p_doc = sub.add_parser(
        "doctor",
        parents=[json_parent],
        help="Run browsernerd -doctor with merged machine.yaml, secrets.env, and verified trust.",
    )
    ws_grp = p_doc.add_mutually_exclusive_group()
    ws_grp.add_argument("--workspace", help="Workspace directory (defaults to cwd).")
    ws_grp.add_argument("--no-workspace", action="store_true", help="Check machine readiness without a workspace.")
    p_doc.add_argument(
        "--allow-unset-secrets",
        action="store_true",
        help="Return exit 0 when workspace checks pass and only value_env secrets remain unset.",
    )
    p_doc.set_defaults(func=_cmd_doctor)

    p_tr = sub.add_parser(
        "trust",
        parents=[json_parent],
        help="Pin the current SHA-256 of .browsernerd/config.yaml in trusted-workspaces.json.",
    )
    p_tr.add_argument("--workspace", help="Workspace directory (defaults to cwd).")
    p_tr.set_defaults(func=_cmd_trust)

    p_un = sub.add_parser(
        "untrust",
        parents=[json_parent],
        help="Remove a workspace from trusted-workspaces.json.",
    )
    p_un.add_argument("--workspace", help="Workspace directory (defaults to cwd).")
    p_un.set_defaults(func=_cmd_untrust)

    p_ep = sub.add_parser(
        "env-path",
        parents=[json_parent],
        help="Show canonical secrets.env path and key names (never values).",
    )
    p_ep.add_argument("--workspace", help="Workspace directory (defaults to cwd).")
    p_ep.set_defaults(func=_cmd_env_path)

    p_rb = sub.add_parser(
        "rebuild",
        parents=[json_parent],
        help="Rebuild browsernerd in dev mode via go run ./cmd/rebuild.",
    )
    p_rb.set_defaults(func=_cmd_rebuild)

    p_st = sub.add_parser(
        "status",
        parents=[json_parent],
        help="Show one-shot BrowserNERD machine and workspace status summary.",
    )
    p_st.add_argument("--workspace", help="Workspace directory (defaults to cwd if .browsernerd/config.yaml exists).")
    p_st.set_defaults(func=_cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "json"):
        args.json = False
    try:
        return int(args.func(args))
    except OSError as exc:
        msg = f"I/O error: {exc}"
        _emit({"status": "error", "error": msg}, bool(args.json), [f"error: {msg}"])
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
