#!/usr/bin/env python3
"""Global installer for the BrowserNERD Antigravity 2.0 plugin.

Links or copies bin/browsernerd, installs ~/.gemini/config/plugins/browsernerd
(or --link-dir), and runs bn_ctl.py machine-init.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bn_common as bn  # noqa: E402


def _emit(payload: dict[str, Any], as_json: bool, lines: list[str] | None = None) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    if lines is not None:
        for line in lines:
            print(line)
        return
    print(json.dumps(payload, indent=2))


def _copy_atomic(src: Path, dst: Path, mode: int = 0o755) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.tmp.{os.getpid()}"
    try:
        shutil.copy2(src, tmp)
        os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _ignore_copy(_dir: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for name in names:
        if name == "__pycache__" or name.endswith((".pyc", ".pyo")):
            ignored.add(name)
    return ignored


def _find_source_dir(plugin_root: Path, explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit).expanduser().resolve()
    if (
        len(plugin_root.parents) >= 3
        and plugin_root.parents[0].name == "plugins"
        and plugin_root.parents[1].name == ".agents"
    ):
        repo = plugin_root.parents[2]
        if (repo / "mcp-server" / "go.mod").is_file():
            return repo
    return None


def _build_binary(source_dir: Path) -> tuple[bool, str]:
    mcp_dir = source_dir / "mcp-server"
    if not (mcp_dir / "go.mod").is_file():
        return False, f"go.mod not found at {mcp_dir / 'go.mod'}"
    if not shutil.which("go"):
        return False, "go toolchain not found on PATH"
    (mcp_dir / "bin").mkdir(parents=True, exist_ok=True)
    if (mcp_dir / "cmd" / "rebuild" / "main.go").is_file():
        cmd = ["go", "run", "./cmd/rebuild"]
    else:
        cmd = [
            "go",
            "build",
            "-ldflags",
            "-X browsernerd-mcp-server/internal/buildinfo.Version=1.4.0",
            "-o",
            "bin/browsernerd",
            "./cmd/server",
        ]
    proc = subprocess.run(
        cmd,
        cwd=str(mcp_dir),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip() or f"build exited {proc.returncode}"
    return True, str(mcp_dir / "bin" / "browsernerd")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="install_global.py",
        description="Install the BrowserNERD global Antigravity 2.0 plugin.",
        epilog=(
            "Exit codes: 0 success, 1 machine-init failed, 2 invocation/build/link error.\n"
            "Example: python3 -B scripts/install_global.py --source-dir /path/to/browserNerd --mode dev --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--source-dir", help="Path to the browserNerd source repository.")
    parser.add_argument(
        "--mode",
        choices=["dev", "portable"],
        default="dev",
        help="dev symlinks binary & plugin dir; portable copies both (default: dev).",
    )
    parser.add_argument("--no-build", action="store_true", help="Skip building mcp-server/bin/browsernerd if missing.")
    iso_grp = parser.add_mutually_exclusive_group()
    iso_grp.add_argument(
        "--isolated-display",
        dest="isolated_display",
        action="store_true",
        default=None,
        help="Forward --isolated-display to bn_ctl.py machine-init.",
    )
    iso_grp.add_argument(
        "--no-isolated-display",
        dest="isolated_display",
        action="store_false",
        default=None,
        help="Forward --no-isolated-display to bn_ctl.py machine-init.",
    )
    parser.add_argument(
        "--link-dir",
        help=f"Target global install path (default: {bn.DEFAULT_PLUGIN_LINK}).",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(args.json)

    plugin_root = bn.plugin_root_from_file(__file__)
    source_dir = _find_source_dir(plugin_root, args.source_dir)
    link_dir = Path(args.link_dir).expanduser().resolve() if args.link_dir else bn.DEFAULT_PLUGIN_LINK

    source_bin: Path | None = None
    if source_dir is not None:
        candidate = source_dir / "mcp-server" / "bin" / "browsernerd"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            source_bin = candidate
        elif not args.no_build:
            ok, detail = _build_binary(source_dir)
            if not ok:
                _emit(
                    {"status": "error", "error": f"binary build failed: {detail}"},
                    as_json,
                    [f"error: binary build failed: {detail}"],
                )
                return 2
            source_bin = Path(detail)
    else:
        found = bn.resolve_binary(plugin_root)
        source_bin = found

    if source_bin is None or not source_bin.is_file():
        msg = "browsernerd binary not found; supply --source-dir or add browsernerd to PATH"
        _emit({"status": "error", "error": msg}, as_json, [f"error: {msg}"])
        return 2

    # Install bin/browsernerd (in portable mode targeting another dir, write ONLY to link_dir/bin).
    different_link_target = link_dir.resolve() != plugin_root.resolve()
    if args.mode == "dev":
        target_bin = plugin_root / "bin" / "browsernerd"
        target_bin.parent.mkdir(parents=True, exist_ok=True)
        if target_bin.is_symlink() or target_bin.exists():
            if target_bin.resolve() != source_bin.resolve() or not target_bin.is_symlink():
                target_bin.unlink()
                target_bin.symlink_to(source_bin)
        else:
            target_bin.symlink_to(source_bin)
    elif not different_link_target:
        target_bin = plugin_root / "bin" / "browsernerd"
        target_bin.parent.mkdir(parents=True, exist_ok=True)
        if target_bin.is_symlink():
            target_bin.unlink()
        if target_bin.resolve() != source_bin.resolve():
            _copy_atomic(source_bin, target_bin, mode=0o755)
    else:
        target_bin = link_dir / "bin" / "browsernerd"

    # Install <link_dir>
    link_dir.parent.mkdir(parents=True, exist_ok=True)
    link_action = "kept"
    if args.mode == "dev":
        if link_dir.is_symlink():
            if link_dir.resolve() != plugin_root.resolve():
                link_dir.unlink()
                link_dir.symlink_to(plugin_root)
                link_action = "relinked"
        elif link_dir.exists():
            if different_link_target:
                msg = f"refusing to replace existing non-symlink directory: {link_dir}"
                _emit({"status": "error", "error": msg}, as_json, [f"error: {msg}"])
                return 2
        else:
            link_dir.symlink_to(plugin_root)
            link_action = "symlinked"
    else:
        if link_dir.is_symlink():
            link_dir.unlink()
        if different_link_target:
            staging = link_dir.parent / f".{link_dir.name}.staging.{os.getpid()}"
            if staging.exists():
                shutil.rmtree(staging)
            shutil.copytree(plugin_root, staging, symlinks=False, ignore=_ignore_copy)
            staging_bin = staging / "bin" / "browsernerd"
            staging_bin.parent.mkdir(parents=True, exist_ok=True)
            if staging_bin.is_symlink():
                staging_bin.unlink()
            _copy_atomic(source_bin, staging_bin, mode=0o755)
            backup = link_dir.parent / f".{link_dir.name}.old.{os.getpid()}"
            if link_dir.exists():
                os.replace(link_dir, backup)
            os.replace(staging, link_dir)
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            link_action = "copied"

    ctl_script = (link_dir / "scripts" / "bn_ctl.py") if (link_dir / "scripts" / "bn_ctl.py").is_file() else (_SCRIPT_DIR / "bn_ctl.py")
    mi_cmd = [sys.executable, "-B", str(ctl_script), "machine-init", "--json"]
    if args.isolated_display is True:
        mi_cmd.extend(["--isolated-display", "--force"])
    elif args.isolated_display is False:
        mi_cmd.extend(["--no-isolated-display", "--force"])

    proc = subprocess.run(mi_cmd, capture_output=True, text=True, timeout=20, check=False)
    mi_payload: dict[str, Any] | None = None
    try:
        parsed = json.loads(proc.stdout)
        if isinstance(parsed, dict):
            mi_payload = parsed
    except json.JSONDecodeError:
        mi_payload = None

    ok = proc.returncode == 0
    payload = {
        "status": "ok" if ok else "failed",
        "mode": args.mode,
        "plugin_root": str(plugin_root),
        "link_dir": str(link_dir),
        "link_action": link_action,
        "binary_source": str(source_bin),
        "plugin_binary": str(target_bin),
        "machine_init_exit_code": proc.returncode,
        "machine_init": mi_payload,
    }
    if not ok and mi_payload is None:
        payload["machine_init_stderr"] = proc.stderr.strip()

    lines = [
        f"install_global: {'ok' if ok else 'failed'} (mode={args.mode})",
        f"  plugin_root: {plugin_root}",
        f"  link_dir:    {link_dir} ({link_action})",
        f"  binary:      {target_bin} -> {source_bin}" if args.mode == "dev" else f"  binary:      {target_bin} (copied)",
    ]
    _emit(payload, as_json, lines)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
