#!/usr/bin/env python3
"""Shared stdio MCP launcher invoked by BrowserNERD workspace stubs.

Loads host-local machine.yaml, injects out-of-workspace 0600 secrets.env inertly
(falling back to .browsernerd/local.env with a stderr hygiene warning), verifies
the SHA-256 trust pin before appending --trust-workspace-config, and os.execve's
browsernerd over stdio.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bn_common as bn  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bn_launcher.py",
        description="Shared stdio MCP launcher for BrowserNERD workspace stubs.",
        epilog=(
            "Exit codes: 0 dry-run ok, 2 invocation/missing-binary error (live mode execs browsernerd).\n"
            "Example: python3 -B scripts/bn_launcher.py --workspace-dir /path/to/repo --dry-run --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--workspace-dir",
        required=True,
        help="Absolute path to the target workspace root.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print resolved launch configuration (secret key names only) without execing.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output when used with --dry-run or on errors.",
    )
    return parser


def _emit_error(msg: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"status": "error", "error": msg}, indent=2))
    else:
        sys.stderr.write(f"bn_launcher: {msg}\n")
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    raw_ws = Path(args.workspace_dir).expanduser()
    if not raw_ws.is_absolute():
        return _emit_error(f"--workspace-dir must be an absolute path: {args.workspace_dir}", args.json)
    ws = bn.canonical_workspace(raw_ws)
    if not ws.is_dir():
        return _emit_error(f"workspace directory does not exist: {ws}", args.json)

    binary = bn.resolve_binary()
    if binary is None:
        return _emit_error(
            "browsernerd binary not found; run install_global.py or add browsernerd to PATH",
            args.json,
        )

    data_dir = bn.resolve_data_dir()
    machine_cfg = bn.machine_config_path(data_dir)
    launch_argv: list[str] = [str(binary)]
    if machine_cfg.is_file():
        launch_argv.extend(["--config", str(machine_cfg)])
    launch_argv.extend(["--workspace-dir", str(ws)])

    cfg_path = bn.workspace_config_path(ws)
    priv_keys = bn.scan_privileged_keys(cfg_path, ws) if cfg_path.is_file() else []
    trusted, trust_status, _entry = bn.is_workspace_trusted(ws, data_dir)
    warnings: list[str] = []

    if trusted:
        launch_argv.append("--trust-workspace-config")
    elif trust_status == "drift":
        warnings.append(
            f"workspace config hash drifted since last approval; trust pin NOT applied. "
            f"Re-approve with: python3 -B {_SCRIPT_DIR / 'bn_ctl.py'} trust --workspace {ws}"
        )
    elif priv_keys:
        warnings.append(
            f"workspace config contains privileged keys ({', '.join(priv_keys)}) without a trust pin."
        )

    secrets_env, secrets_source, secret_warnings = bn.load_workspace_secrets(ws, data_dir)
    warnings.extend(secret_warnings)

    secrets_mode = bn.file_mode_octal(Path(secrets_source)) if secrets_source else None
    loaded_keys = sorted(secrets_env.keys())

    if args.dry_run:
        payload: dict[str, Any] = {
            "status": "ok",
            "data_dir": str(data_dir),
            "binary": str(binary),
            "argv": launch_argv,
            "workspace_dir": str(ws),
            "repo_id": bn.repo_id(ws),
            "config_path": str(machine_cfg) if machine_cfg.is_file() else None,
            "trust_status": trust_status,
            "trust_flag_applied": trusted,
            "privileged_keys": priv_keys,
            "secrets_source": secrets_source,
            "secrets_mode": secrets_mode,
            "loaded_env_keys": loaded_keys,
            "warnings": warnings,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"binary:      {binary}")
            print(f"workspace:   {ws} (repo_id={payload['repo_id']})")
            print(f"config:      {payload['config_path'] or '(none)'}")
            print(f"trust:       {trust_status} (flag={trusted})")
            print(f"secrets:     {secrets_source or '(none)'} (mode={secrets_mode or 'n/a'})")
            print(f"env_keys:    {', '.join(loaded_keys) if loaded_keys else '(none)'}")
            print(f"argv:        {' '.join(launch_argv)}")
            for w in warnings:
                print(f"warning:     {w}")
        return 0

    for w in warnings:
        sys.stderr.write(f"bn_launcher warning: {w}\n")

    child_env = os.environ.copy()
    for key, val in secrets_env.items():
        if not child_env.get(key):
            child_env[key] = val

    try:
        os.execve(str(binary), launch_argv, child_env)
    except OSError as exc:
        return _emit_error(f"failed to exec {binary}: {exc}", args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
