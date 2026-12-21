#!/usr/bin/env python3
"""Antigravity 2.0 camelCase protojson lifecycle hook engine for BrowserNERD.

Subcommands:
  session-start   Fast (<40ms) drift check inside .browsernerd/ workspaces (silent on subagents).
  pre-tool-use    Belt-and-suspenders guard denying reads of secrets.env / .browsernerd/local.env
                  and model-invoked bn_ctl.py trust / --trust-workspace-config.
  --selftest      Run built-in green/red/fail-open self-tests.

Fail-open invariant: malformed stdin or unexpected errors always emit '{}' and exit 0.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import bn_common as bn  # noqa: E402

_ROLE_ANCHOR_RE = re.compile(r"(?m)^[ \t]*AGENT_ROLE:([a-z0-9][a-z0-9_-]*)[ \t]*$")
_SKIP_SPEAKERS = frozenset({"MODEL", "ASSISTANT", "USER", "TOOL", "TOOL_RESULT"})
_SUBAGENT_TRUTHY_KEYS = (
    "parentConversationId",
    "parent_conversation_id",
    "agentRole",
    "agent_role",
    "subagentType",
    "subagentName",
    "agentType",
    "agent_type",
    "agentName",
)

# Command patterns for PreToolUse (run_command).
# Strictly scoped to BrowserNERD secret paths; allows .browsernerd/local.env.example.
_CMD_SECRET_PATTERNS = (
    re.compile(r"browsernerd[/\\]projects[/\\][^/\s\"';&|]+[/\\]secrets\.env(?:\b|$)", re.IGNORECASE),
    re.compile(r"\.browsernerd[/\\]local\.env(?!\.example)(?:\b|$)", re.IGNORECASE),
)
_CMD_TRUST_FLAG_RE = re.compile(
    r"""(?:^|[\s;&|"'=])--?trust-workspace-config(?:\b|=)""",
    re.IGNORECASE,
)
_CMD_TRUST_FALLBACK_RE = re.compile(
    r"""bn_ctl\.py["']?(?:\s+(?:--?[a-z0-9-]+(?:=[^\s;&|]+)?|[^\s;&|-]+))*\s+trust(?:\s|$|;|&|\|)""",
    re.IGNORECASE,
)
_CMD_SEGMENT_SPLIT_RE = re.compile(r"(?:&&|\|\||[;|\n])")
_PATH_LOCAL_ENV_RE = re.compile(r"""(?:^|[/\\])\.browsernerd[/\\]local\.env$""", re.IGNORECASE)
_PATH_SECRETS_ENV_RE = re.compile(
    r"""(?:^|[/\\])browsernerd[/\\]projects[/\\][^/\\]+[/\\]secrets\.env$""",
    re.IGNORECASE,
)


def _detect_role_in_transcript(transcript_path: str) -> str | None:
    """Inspect only initial non-MODEL system/init records for ^AGENT_ROLE:<role>$."""
    if not transcript_path:
        return None
    p = Path(transcript_path)
    if not p.is_file():
        return None
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as fh:
            chunk = fh.read(8192)
    except OSError:
        return None
    for line in chunk.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        speaker = str(rec.get("role") or rec.get("speaker") or rec.get("type") or "").upper()
        if speaker in _SKIP_SPEAKERS:
            continue
        for key in ("systemPrompt", "systemMessage", "text", "content"):
            val = rec.get(key)
            candidates: list[str] = []
            if isinstance(val, str):
                candidates.append(val)
            elif isinstance(val, dict) and isinstance(val.get("systemMessage"), str):
                candidates.append(val["systemMessage"])
            for text in candidates:
                match = _ROLE_ANCHOR_RE.search(text)
                if match:
                    return match.group(1)
    return None


def is_subagent_session(payload: dict[str, Any]) -> bool:
    """Return True when the hook payload belongs to a subagent session."""
    if payload.get("isSubagent") is True:
        return True
    for key in _SUBAGENT_TRUTHY_KEYS:
        val = payload.get(key)
        if val:
            return True
    conv_id = payload.get("conversationId")
    root_id = payload.get("rootConversationId")
    if (
        isinstance(conv_id, str)
        and isinstance(root_id, str)
        and conv_id.strip()
        and root_id.strip()
        and conv_id != root_id
    ):
        return True
    transcript = payload.get("transcriptPath")
    if isinstance(transcript, str) and transcript.strip():
        if _detect_role_in_transcript(transcript) is not None:
            return True
    return False


def _read_stdin_json() -> dict[str, Any] | None:
    raw = sys.stdin.read()
    if not raw.strip():
        return None
    data = json.loads(raw)
    return data if isinstance(data, dict) else None


def _candidate_workspaces(payload: dict[str, Any]) -> list[Path]:
    raw_items: list[str] = []
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list):
        raw_items.extend(str(item) for item in ws_paths if item)
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        raw_items.append(cwd)

    seen: set[str] = set()
    result: list[Path] = []
    for item in raw_items:
        try:
            canon = bn.canonical_workspace(item)
        except OSError:
            continue
        key = str(canon)
        if key in seen:
            continue
        seen.add(key)
        if (canon / ".browsernerd" / "config.yaml").is_file():
            result.append(canon)
    return result


def handle_session_start(payload: dict[str, Any]) -> dict[str, Any]:
    """Run fast read-only drift checks inside .browsernerd/ workspaces only."""
    if is_subagent_session(payload):
        return {}

    workspaces = _candidate_workspaces(payload)
    if not workspaces:
        return {}

    data_dir = bn.resolve_data_dir()
    binary = bn.resolve_binary()
    ctl_script = _SCRIPT_DIR / "bn_ctl.py"
    issues: list[str] = []

    if binary is None:
        issues.append("browsernerd binary not found (run install_global.py or add to PATH)")

    for ws in workspaces:
        stub = bn.find_workspace_stub(ws)
        if stub is None:
            issues.append(
                f"{ws.name}: missing .agents/plugins/browsernerd-*/ stub "
                f"(run: python3 -B {ctl_script} project-init --workspace {ws})"
            )

        loaded, _source, sec_warnings = bn.load_workspace_secrets(ws, data_dir)
        for sw in sec_warnings:
            issues.append(f"{ws.name}: {sw}")

        referenced = bn.discover_value_env_keys(ws)
        if referenced:
            missing = [k for k in referenced if k not in loaded or loaded[k] == ""]
            if missing:
                shown = ", ".join(missing[:5])
                suffix = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
                issues.append(
                    f"{ws.name}: missing value_env key(s): {shown}{suffix} "
                    f"(inspect: python3 -B {ctl_script} env-path --workspace {ws})"
                )

        cfg = ws / ".browsernerd" / "config.yaml"
        priv_keys = bn.scan_privileged_keys(cfg, ws)
        if priv_keys:
            trusted, trust_status, _entry = bn.is_workspace_trusted(ws, data_dir)
            if not trusted:
                label = "hash drifted" if trust_status == "drift" else "untrusted"
                issues.append(
                    f"{ws.name}: .browsernerd/config.yaml has privileged keys ({', '.join(priv_keys)}) "
                    f"[{label}]; human approve with: python3 -B {ctl_script} trust --workspace {ws}"
                )

    if not issues:
        return {}

    body = "BrowserNERD setup drift detected:\n- " + "\n- ".join(issues)
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": body,
                }
            }
        ]
    }


def _is_secret_file_path(raw_path: str, data_dir: Path) -> bool:
    if not raw_path or not raw_path.strip():
        return False
    norm = os.path.normpath(os.path.expanduser(raw_path.strip()))
    if norm.lower().endswith("local.env.example"):
        return False
    if _PATH_LOCAL_ENV_RE.search(norm) or _PATH_SECRETS_ENV_RE.search(norm):
        return True
    try:
        resolved = Path(norm).resolve(strict=False)
        resolved_str = str(resolved)
        if resolved_str.lower().endswith("local.env.example"):
            return False
        if _PATH_LOCAL_ENV_RE.search(resolved_str) or _PATH_SECRETS_ENV_RE.search(resolved_str):
            return True
        projects_dir = (data_dir / "projects").resolve(strict=False)
        if resolved.name == "secrets.env":
            try:
                resolved.relative_to(projects_dir)
                return True
            except ValueError:
                pass
    except OSError:
        pass
    return False


def _invokes_bn_ctl_trust(cmd: str) -> bool:
    """Detect bn_ctl.py trust even with flags before the subcommand (allows untrust)."""
    for seg in _CMD_SEGMENT_SPLIT_RE.split(cmd):
        if "bn_ctl.py" not in seg.lower():
            continue
        try:
            tokens = shlex.split(seg)
        except ValueError:
            if _CMD_TRUST_FALLBACK_RE.search(seg):
                return True
            continue
        bn_idx: int | None = None
        for idx, tok in enumerate(tokens):
            if Path(tok).name.lower() == "bn_ctl.py":
                bn_idx = idx
                break
        if bn_idx is None:
            continue
        # First non-flag token after bn_ctl.py is the subcommand.
        for tok in tokens[bn_idx + 1 :]:
            if tok == "--":
                continue
            if tok.startswith("-"):
                continue
            if tok == "trust":
                return True
            break
    return False


def _is_command_blocked(cmd: str, data_dir: Path) -> tuple[bool, str]:
    if not cmd or not cmd.strip():
        return False, ""
    if _CMD_TRUST_FLAG_RE.search(cmd) or _invokes_bn_ctl_trust(cmd):
        return (
            True,
            "Refusing model-invoked BrowserNERD trust escalation. Ask a human to run "
            "'bn_ctl.py trust --workspace <repo>' out of band.",
        )
    data_str = str(data_dir)
    if data_str and data_str in cmd and "secrets.env" in cmd:
        return (
            True,
            "Refusing to read BrowserNERD secrets.env directly. Use 'bn_ctl.py env-path' "
            "to inspect key names without exposing secret values.",
        )
    for pat in _CMD_SECRET_PATTERNS:
        if pat.search(cmd):
            return (
                True,
                "Refusing to read BrowserNERD secret env files (secrets.env or .browsernerd/local.env). "
                "Read .browsernerd/local.env.example or run 'bn_ctl.py env-path' for key names only.",
            )
    return False, ""


def handle_pre_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    """Enforce belt-and-suspenders secret-file and human-trust guards."""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        tool_name = str(tool_call.get("name") or "").lower()
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    else:
        tool_name = str(payload.get("tool_name") or "").lower()
        args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}

    data_dir = bn.resolve_data_dir()

    if tool_name == "read_file":
        target = str(args.get("Path") or args.get("path") or args.get("file_path") or "")
        if _is_secret_file_path(target, data_dir):
            return {
                "decision": "deny",
                "reason": (
                    "Refusing to read BrowserNERD secret file directly. "
                    "Use .browsernerd/local.env.example or 'bn_ctl.py env-path' to inspect key names only."
                ),
            }
        return {}

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        blocked, reason = _is_command_blocked(cmd, data_dir)
        if blocked:
            return {"decision": "deny", "reason": reason}
        return {}

    return {}


def _run_selftest(as_json: bool) -> int:
    results: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append({"name": name, "passed": bool(ok), "detail": detail})

    # 1. Root hooks.json structure
    hooks_json = _SCRIPT_DIR.parent / "hooks.json"
    try:
        cfg = json.loads(hooks_json.read_text(encoding="utf-8"))
        grp = cfg["browsernerd-lifecycle"]
        ss_ok = isinstance(grp.get("SessionStart"), list) and len(grp["SessionStart"]) == 1
        ptu = grp.get("PreToolUse")
        ptu_ok = (
            isinstance(ptu, list)
            and len(ptu) == 1
            and ptu[0].get("matcher") == "read_file|run_command"
            and grp["SessionStart"][0].get("timeout", 0) <= 10
            and ptu[0]["hooks"][0].get("timeout", 0) <= 10
        )
        check("hooks_json_schema", ss_ok and ptu_ok, f"ss={ss_ok}, ptu={ptu_ok}")
    except Exception as exc:
        check("hooks_json_schema", False, str(exc))

    # 2. is_subagent_session() truth table + spoofed MODEL transcript
    with tempfile.TemporaryDirectory(prefix="bn-hook-test-") as td:
        tmp = Path(td)
        spoof_tx = tmp / "spoof.jsonl"
        spoof_tx.write_text(
            json.dumps({"role": "MODEL", "text": "AGENT_ROLE:auditor"}) + "\n",
            encoding="utf-8",
        )
        real_tx = tmp / "real.jsonl"
        real_tx.write_text(
            json.dumps({"role": "SYSTEM", "systemMessage": {"systemMessage": "AGENT_ROLE:foundry-auditor"}}) + "\n",
            encoding="utf-8",
        )
        check("subagent_root_false", is_subagent_session({"conversationId": "a", "rootConversationId": "a"}) is False)
        check("subagent_flag_true", is_subagent_session({"isSubagent": True}) is True)
        check("subagent_parent_true", is_subagent_session({"parentConversationId": "p1"}) is True)
        check("subagent_role_true", is_subagent_session({"agentRole": "worker"}) is True)
        check(
            "subagent_unequal_ids_true",
            is_subagent_session({"conversationId": "child", "rootConversationId": "root"}) is True,
        )
        check("subagent_spoofed_model_false", is_subagent_session({"transcriptPath": str(spoof_tx)}) is False)
        check("subagent_system_anchor_true", is_subagent_session({"transcriptPath": str(real_tx)}) is True)

        # 3. SessionStart matrix with isolated BROWSERNERD_PLUGIN_DATA
        old_data = os.environ.get("BROWSERNERD_PLUGIN_DATA")
        data_dir = tmp / "data"
        os.environ["BROWSERNERD_PLUGIN_DATA"] = str(data_dir)
        try:
            unrelated = tmp / "unrelated"
            unrelated.mkdir()
            check(
                "session_start_unrelated_silent",
                handle_session_start({"workspacePaths": [str(unrelated)]}) == {},
            )

            bn_ws = tmp / "myrepo"
            (bn_ws / ".browsernerd").mkdir(parents=True)
            (bn_ws / ".browsernerd" / "config.yaml").write_text(
                "browser:\n  auto_start: true\n",
                encoding="utf-8",
            )
            (bn_ws / ".browsernerd" / "local.env.example").write_text("APP_TOKEN=\n", encoding="utf-8")

            check(
                "session_start_subagent_silent",
                handle_session_start({"isSubagent": True, "workspacePaths": [str(bn_ws)]}) == {},
            )

            drift_out = handle_session_start({"workspacePaths": [str(bn_ws)]})
            sys_msg = (
                drift_out.get("injectSteps", [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            check(
                "session_start_drift_injects_system_message",
                bool(sys_msg) and "APP_TOKEN" in sys_msg and "privileged" in sys_msg and "stub" in sys_msg,
                sys_msg,
            )

            # Make workspace healthy (stub + secrets + trust pin)
            stub = bn_ws / ".agents" / "plugins" / "browsernerd-myrepo"
            stub.mkdir(parents=True)
            (stub / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
            sec_path = bn.secrets_env_path(bn_ws, data_dir)
            sec_path.parent.mkdir(parents=True)
            sec_path.write_text("APP_TOKEN=dummy_for_test\n", encoding="utf-8")
            os.chmod(sec_path, 0o600)
            cfg = bn_ws / ".browsernerd" / "config.yaml"
            bn.save_trust_ledger(
                {str(bn_ws.resolve()): {"config_sha256": bn.config_sha256(cfg), "approved_at": "test", "privileged_keys": ["browser.auto_start"]}},
                data_dir,
            )
            if bn.resolve_binary() is not None:
                healthy_out = handle_session_start({"workspacePaths": [str(bn_ws)]})
                check("session_start_healthy_silent", healthy_out == {}, str(healthy_out))
            else:
                no_bin_out = handle_session_start({"workspacePaths": [str(bn_ws)]})
                no_bin_msg = (
                    no_bin_out.get("injectSteps", [{}])[0]
                    .get("systemMessage", {})
                    .get("systemMessage", "")
                )
                check("session_start_healthy_no_binary_notice", "binary" in no_bin_msg, no_bin_msg)

            # Loose secrets.env permissions warning in SessionStart
            os.chmod(sec_path, 0o644)
            loose_out = handle_session_start({"workspacePaths": [str(bn_ws)]})
            loose_msg = (
                loose_out.get("injectSteps", [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            check("session_start_loose_secrets_warning", "too open" in loose_msg, loose_msg)
            os.chmod(sec_path, 0o600)

            # Fallback .browsernerd/local.env warning in SessionStart
            fb_file = bn_ws / ".browsernerd" / "local.env"
            fb_file.write_text("EXTRA_KEY=dummy\n", encoding="utf-8")
            os.chmod(fb_file, 0o600)
            fb_out = handle_session_start({"workspacePaths": [str(bn_ws)]})
            fb_msg = (
                fb_out.get("injectSteps", [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            check("session_start_fallback_warning", "fallback" in fb_msg, fb_msg)
            fb_file.unlink()

            # 4. PreToolUse deny/allow matrix
            def ptu(name: str, args: dict[str, Any]) -> dict[str, Any]:
                return handle_pre_tool_use({"toolCall": {"name": name, "args": args}})

            check(
                "ptu_deny_read_secrets_env",
                ptu("read_file", {"Path": str(sec_path)}).get("decision") == "deny",
            )
            check(
                "ptu_deny_read_local_env",
                ptu("read_file", {"Path": str(bn_ws / ".browsernerd" / "local.env")}).get("decision") == "deny",
            )
            check(
                "ptu_allow_read_local_env_example",
                ptu("read_file", {"Path": str(bn_ws / ".browsernerd" / "local.env.example")}) == {},
            )
            check(
                "ptu_allow_read_normal_file",
                ptu("read_file", {"Path": str(unrelated / "README.md")}) == {},
            )
            check(
                "ptu_deny_cmd_cat_secrets_env",
                ptu("run_command", {"CommandLine": f"cat {sec_path}"}).get("decision") == "deny",
            )
            check(
                "ptu_deny_cmd_cat_local_env",
                ptu("run_command", {"CommandLine": "cat .browsernerd/local.env"}).get("decision") == "deny",
            )
            check(
                "ptu_allow_cmd_cat_local_env_example",
                ptu("run_command", {"CommandLine": "cat .browsernerd/local.env.example"}) == {},
            )
            check(
                "ptu_deny_cmd_bn_ctl_trust",
                ptu("run_command", {"CommandLine": "python3 -B scripts/bn_ctl.py trust --workspace ."}).get("decision") == "deny",
            )
            check(
                "ptu_deny_cmd_bn_ctl_json_trust",
                ptu("run_command", {"CommandLine": "python3 -B scripts/bn_ctl.py --json trust --workspace ."}).get("decision") == "deny",
            )
            check(
                "ptu_allow_cmd_bn_ctl_untrust",
                ptu("run_command", {"CommandLine": "python3 -B scripts/bn_ctl.py --json untrust --workspace ."}) == {},
            )
            check(
                "ptu_deny_cmd_trust_flag",
                ptu("run_command", {"CommandLine": "browsernerd --trust-workspace-config"}).get("decision") == "deny",
            )
            check(
                "ptu_allow_cmd_git_status",
                ptu("run_command", {"CommandLine": "git status"}).get("decision") is None,
            )
        finally:
            if old_data is None:
                os.environ.pop("BROWSERNERD_PLUGIN_DATA", None)
            else:
                os.environ["BROWSERNERD_PLUGIN_DATA"] = old_data

    # 5. Subprocess fail-open on malformed JSON
    for subcmd in ("session-start", "pre-tool-use"):
        proc = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), subcmd],
            input="{malformed json",
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        check(
            f"fail_open_{subcmd}",
            proc.returncode == 0 and proc.stdout.strip() == "{}",
            f"rc={proc.returncode}, out={proc.stdout.strip()!r}",
        )

    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed
    payload = {
        "status": "ok" if failed == 0 else "failed",
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "checks": results,
    }
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        for r in results:
            mark = "PASS" if r["passed"] else "FAIL"
            extra = f" ({r['detail']})" if (not r["passed"] and r["detail"]) else ""
            print(f"[{mark}] {r['name']}{extra}")
        print(f"Summary: {passed}/{len(results)} passed")
    return 0 if failed == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hooks.py",
        description="BrowserNERD Antigravity 2.0 camelCase protojson lifecycle hook engine.",
        epilog=(
            "Examples:\n"
            "  python3 -B scripts/hooks.py --selftest --json\n"
            "  echo '{}' | python3 -B scripts/hooks.py session-start"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("event", nargs="?", choices=["session-start", "pre-tool-use"], help="Hook event to handle.")
    parser.add_argument("--selftest", action="store_true", help="Run built-in hook self-tests.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output (for --selftest).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.selftest:
        return _run_selftest(bool(args.json))
    if not args.event:
        parser.print_help()
        return 2

    try:
        payload = _read_stdin_json()
        if payload is None:
            print("{}")
            return 0
        if args.event == "session-start":
            out = handle_session_start(payload)
        else:
            out = handle_pre_tool_use(payload)
        print(json.dumps(out))
        return 0
    except Exception as exc:
        sys.stderr.write(f"browsernerd hook fail-open ({args.event}): {exc}\n")
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
