"""Shared stdlib-only core library for the BrowserNERD global plugin."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VALUE_ENV_YAML_RE = re.compile(r"""(?:^|[\s,{])value_env\s*:\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?""")
VALUE_ENV_JSON_RE = re.compile(r'"value_env"\s*:\s*"([A-Za-z_][A-Za-z0-9_]*)"')
MAX_SLUG_LEN = 11
MAX_FIXTURE_FILES = 200
MAX_FIXTURE_BYTES = 256 * 1024
GLOBAL_PLUGIN_NAME = "browsernerd"
TRUST_LEDGER_FILENAME = "trusted-workspaces.json"
MACHINE_CONFIG_FILENAME = "machine.yaml"
DEFAULT_PLUGIN_LINK = Path.home() / ".gemini" / "config" / "plugins" / GLOBAL_PLUGIN_NAME


def plugin_root_from_file(file_path: str | Path | None = None) -> Path:
    """Return the global plugin root directory containing scripts/."""
    base = Path(file_path) if file_path is not None else Path(__file__)
    return base.resolve().parent.parent


def resolve_data_dir() -> Path:
    """Resolve the single canonical host-local BrowserNERD data directory.

    Order:
      1. BROWSERNERD_PLUGIN_DATA (explicit override for tests / custom hosts)
      2. ${XDG_DATA_HOME:-~/.local/share}/browsernerd
    """
    override = os.environ.get("BROWSERNERD_PLUGIN_DATA", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return (base / GLOBAL_PLUGIN_NAME).resolve()


def ensure_private_dir(path: Path, mode: int = 0o700) -> Path:
    """Ensure a directory exists with private permissions."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, mode)
    except OSError:
        pass
    return path


def canonical_workspace(path: str | Path) -> Path:
    """Return the canonical absolute Path for a workspace directory."""
    return Path(path).expanduser().resolve()


def repo_id(ws: str | Path) -> str:
    """Return the deterministic 12-char SHA-256 prefix for a workspace path."""
    canon = str(canonical_workspace(ws))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def repo_slug(ws: str | Path, override: str | None = None) -> str:
    """Compute a lowercase kebab-case slug <= 11 chars.

    On truncation, appends a deterministic 4-char hash suffix derived from the
    canonical workspace path so ``mcp_browsernerd-<slug>_mcp_`` stays <= 32 chars
    (passing ``agy plugin validate --strict`` with zero warnings).
    """
    canon = canonical_workspace(ws)
    raw = (override if override is not None and override.strip() else canon.name) or "workspace"
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-") or "workspace"
    if len(slug) <= MAX_SLUG_LEN:
        return slug
    suffix = hashlib.sha256(str(canon).encode("utf-8")).hexdigest()[:4]
    prefix_budget = MAX_SLUG_LEN - len(suffix) - 1
    prefix = slug[:prefix_budget].rstrip("-")
    if not prefix:
        prefix = "repo"
    return f"{prefix}-{suffix}"


def stub_dir_name(slug: str) -> str:
    """Return the workspace stub plugin directory name for a slug."""
    return f"{GLOBAL_PLUGIN_NAME}-{slug}"


def machine_config_path(data_dir: Path | None = None) -> Path:
    """Return path to host-local machine.yaml."""
    return (data_dir or resolve_data_dir()) / MACHINE_CONFIG_FILENAME


def trust_ledger_path(data_dir: Path | None = None) -> Path:
    """Return path to trusted-workspaces.json."""
    return (data_dir or resolve_data_dir()) / TRUST_LEDGER_FILENAME


def secrets_env_path(ws: str | Path, data_dir: Path | None = None) -> Path:
    """Return path to out-of-workspace secrets.env for a workspace."""
    base = data_dir or resolve_data_dir()
    return base / "projects" / repo_id(ws) / "secrets.env"


def workspace_config_path(ws: str | Path) -> Path:
    """Return <ws>/.browsernerd/config.yaml."""
    return canonical_workspace(ws) / ".browsernerd" / "config.yaml"


def fallback_local_env_path(ws: str | Path) -> Path:
    """Return <ws>/.browsernerd/local.env."""
    return canonical_workspace(ws) / ".browsernerd" / "local.env"


def find_all_workspace_stubs(ws: str | Path) -> list[Path]:
    """Return all existing .agents/plugins/browsernerd-*/ directories sorted by name."""
    plugins_dir = canonical_workspace(ws) / ".agents" / "plugins"
    if not plugins_dir.is_dir():
        return []
    matches: list[Path] = []
    try:
        for child in sorted(plugins_dir.iterdir()):
            if child.is_dir() and child.name.startswith(f"{GLOBAL_PLUGIN_NAME}-"):
                matches.append(child)
    except OSError:
        return []
    return matches


def find_workspace_stub(ws: str | Path) -> Path | None:
    """Return an existing .agents/plugins/browsernerd-*/ stub dir if present."""
    for child in find_all_workspace_stubs(ws):
        if (child / "mcp_config.json").is_file():
            return child
    return None


def file_mode_octal(path: Path) -> str | None:
    """Return POSIX permission bits formatted like '0600', or None if missing."""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        return f"{mode:04o}"
    except OSError:
        return None


def is_mode_too_open(path: Path) -> bool:
    """Return True if group or other permissions are set (mode & 0o077 != 0)."""
    try:
        return (stat.S_IMODE(path.stat().st_mode) & 0o077) != 0
    except OSError:
        return False


def config_sha256(config_path: str | Path) -> str:
    """Return hex SHA-256 digest of a file's raw bytes."""
    digest = hashlib.sha256()
    with Path(config_path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_env_file(path: str | Path) -> dict[str, str]:
    """Parse a KEY=VALUE env file inertly without executing any shell code.

    Ignores blank lines and full-line ``#`` comments. Strips an optional leading
    ``export `` keyword and matching outer single or double quotes.
    """
    env: dict[str, str] = {}
    text = Path(path).read_text(encoding="utf-8")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not ENV_KEY_RE.match(key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            quote = val[0]
            inner = val[1:-1]
            if quote == '"':
                inner = inner.replace('\\"', '"').replace("\\\\", "\\")
            val = inner
        env[key] = val
    return env


def _strip_yaml_comment(line: str) -> str:
    """Strip unquoted '#' comments from a single YAML line."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _split_top_level_commas(inner: str) -> list[str]:
    """Split a YAML flow sequence/mapping body on commas outside quotes/brackets."""
    parts: list[str] = []
    buf: list[str] = []
    in_s = False
    in_d = False
    esc = False
    depth = 0
    for ch in inner:
        if esc:
            buf.append(ch)
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            buf.append(ch)
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                part = "".join(buf).strip()
                if part:
                    parts.append(part)
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _split_top_level_colon(entry: str) -> tuple[str, str] | None:
    """Split a single YAML mapping entry on the first ':' outside quotes."""
    in_s = False
    in_d = False
    esc = False
    for idx, ch in enumerate(entry):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == ":" and not in_s and not in_d:
            return entry[:idx].strip().strip("'\""), entry[idx + 1 :].strip()
    return None


def _parse_yaml_scalar(raw: str) -> Any:
    """Parse a YAML scalar, inline flow list, or inline flow mapping."""
    val = raw.strip()
    if not val or val in ("~", "null", "Null", "NULL"):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        inner = val[1:-1]
        if val[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        mapping: dict[str, Any] = {}
        for part in _split_top_level_commas(inner):
            kv = _split_top_level_colon(part)
            if kv is None:
                continue
            k, v_raw = kv
            mapping[k] = _parse_yaml_scalar(v_raw)
        return mapping
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(part) for part in _split_top_level_commas(inner)]
    return val


def _parse_yaml_subset(text: str) -> dict[str, Any]:
    """Minimal indentation-aware YAML subset parser (zero third-party deps).

    Handles nested mappings, block lists of scalars, block lists of mappings,
    inline flow lists, booleans, and quoted strings sufficient to inspect
    ``.browsernerd/config.yaml`` against ``validateWorkspaceAuthority``.
    """
    tokens: list[tuple[int, str]] = []
    for raw in text.splitlines():
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            # Normalize leading tabs defensively to 2 spaces.
            prefix = raw[: len(raw) - len(raw.lstrip(" \t"))].replace("\t", "  ")
            raw = prefix + raw.lstrip(" \t")
        cleaned = _strip_yaml_comment(raw).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        if idx >= len(tokens):
            return {}, idx
        indent, content = tokens[idx]
        if indent < min_indent:
            return {}, idx
        if content == "-" or content.startswith("- "):
            return parse_list(idx, indent)
        return parse_map(idx, indent)

    def parse_map(idx: int, map_indent: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        while idx < len(tokens):
            indent, content = tokens[idx]
            if indent < map_indent:
                break
            if indent > map_indent:
                idx += 1
                continue
            if content == "-" or content.startswith("- "):
                break
            if ":" not in content:
                idx += 1
                continue
            key, rest = content.split(":", 1)
            key = key.strip().strip("'\"")
            rest = rest.strip()
            idx += 1
            if rest:
                result[key] = _parse_yaml_scalar(rest)
            elif idx < len(tokens) and tokens[idx][0] > map_indent:
                val, idx = parse_block(idx, tokens[idx][0])
                result[key] = val
            else:
                result[key] = None
        return result, idx

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            indent, content = tokens[idx]
            if indent < list_indent:
                break
            if indent > list_indent or not (content == "-" or content.startswith("- ")):
                break
            after_dash = content[1:].strip()
            idx += 1
            if not after_dash:
                if idx < len(tokens) and tokens[idx][0] > list_indent:
                    val, idx = parse_block(idx, tokens[idx][0])
                    items.append(val)
                else:
                    items.append(None)
                continue
            if ":" in after_dash and not (
                after_dash[0] in ("'", '"') and after_dash[-1] == after_dash[0]
            ):
                k, rest = after_dash.split(":", 1)
                k_clean = k.strip().strip("'\"")
                rest_clean = rest.strip()
                item_map: dict[str, Any] = {}
                if rest_clean:
                    item_map[k_clean] = _parse_yaml_scalar(rest_clean)
                elif idx < len(tokens) and tokens[idx][0] > list_indent:
                    val, idx = parse_block(idx, tokens[idx][0])
                    item_map[k_clean] = val
                else:
                    item_map[k_clean] = None
                if idx < len(tokens) and tokens[idx][0] > list_indent:
                    extra, idx = parse_map(idx, tokens[idx][0])
                    item_map.update(extra)
                items.append(item_map)
            else:
                items.append(_parse_yaml_scalar(after_dash))
        return items, idx

    parsed, _ = parse_block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def workspace_path_allowed(ws_dir: Path, raw: Any) -> bool:
    """Mirror config.go:workspacePathAllowed plus symlink escape detection."""
    if raw is None:
        return True
    s = str(raw).strip()
    if not s:
        return True
    if os.path.isabs(s):
        return False
    root = ws_dir.resolve()
    # Lexical check (mirrors config.go:806-815).
    joined = Path(os.path.abspath(str(root / s)))
    try:
        joined.relative_to(root)
    except ValueError:
        return False
    # Symlink escape check (mirrors logs.go:168-171).
    try:
        resolved = (root / s).resolve(strict=False)
        resolved.relative_to(root)
    except (OSError, ValueError):
        return False
    return True


def _get_nested(doc: dict[str, Any], *keys: str) -> tuple[bool, Any]:
    """Return (present, value) for a nested mapping path."""
    cur: Any = doc
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return False, None
        cur = cur[key]
    return True, cur


def scan_privileged_keys(config_path: str | Path, ws_dir: str | Path | None = None) -> list[str]:
    """Scan .browsernerd/config.yaml for privileged authority keys.

    Mirrors ``validateWorkspaceAuthority`` in ``mcp-server/internal/config/config.go``
    and ``confineWorkspaceLogs`` in ``logs.go``, plus ``browser.executable_path`` /
    ``browser.bin_path``. Returns a sorted list of human-readable finding keys.
    """
    cfg_path = Path(config_path)
    if not cfg_path.is_file():
        return []
    if ws_dir is not None:
        root = canonical_workspace(ws_dir)
    elif cfg_path.parent.name == ".browsernerd":
        root = cfg_path.parent.parent.resolve()
    else:
        root = cfg_path.parent.resolve()

    text = cfg_path.read_text(encoding="utf-8", errors="replace")
    doc = _parse_yaml_subset(text)
    findings: list[str] = []

    present, val = _get_nested(doc, "browser", "launch")
    if present and ((isinstance(val, list) and len(val) > 0) or (isinstance(val, str) and val.strip())):
        findings.append("browser.launch")

    present, val = _get_nested(doc, "browser", "auto_start")
    if present and val is True:
        findings.append("browser.auto_start")

    # config.go:752 flags any explicit browser.isolated_display key (even false).
    present, val = _get_nested(doc, "browser", "isolated_display")
    if present and val is not None:
        findings.append("browser.isolated_display")

    present, val = _get_nested(doc, "browser", "debugger_url")
    if present and val is not None and str(val).strip():
        findings.append("browser.debugger_url")

    for bin_key in ("executable_path", "bin_path"):
        present, val = _get_nested(doc, "browser", bin_key)
        if present and val is not None and str(val).strip():
            findings.append(f"browser.{bin_key}")

    present, val = _get_nested(doc, "security", "allow_unsafe_javascript")
    if present and val is True:
        findings.append("security.allow_unsafe_javascript")

    scalar_path_checks = [
        (("server", "log_file"), "server.log_file"),
        (("browser", "session_store"), "browser.session_store"),
        (("browser", "repo_trace", "root_dir"), "browser.repo_trace.root_dir"),
        (("mangle", "schema_path"), "mangle.schema_path"),
        (("recorder", "trace_dir"), "recorder.trace_dir"),
    ]
    for path_keys, label in scalar_path_checks:
        present, val = _get_nested(doc, *path_keys)
        if present and val is not None and not workspace_path_allowed(root, val):
            findings.append(label)

    present, val = _get_nested(doc, "security", "writable_roots")
    if present and isinstance(val, list):
        for item in val:
            if not workspace_path_allowed(root, item):
                findings.append("security.writable_roots")
                break

    present, val = _get_nested(doc, "specs", "sources")
    if present and isinstance(val, list):
        bad_roots = False
        bad_indexes = False
        for src in val:
            if not isinstance(src, dict):
                continue
            for item in src.get("roots") or [] if isinstance(src.get("roots"), list) else []:
                if not workspace_path_allowed(root, item):
                    bad_roots = True
            for item in src.get("indexes") or [] if isinstance(src.get("indexes"), list) else []:
                if not workspace_path_allowed(root, item):
                    bad_indexes = True
        if bad_roots:
            findings.append("specs.sources.roots")
        if bad_indexes:
            findings.append("specs.sources.indexes")

    present, val = _get_nested(doc, "logs", "files")
    if present and isinstance(val, list):
        for item in val:
            if isinstance(item, dict) and item.get("path") is not None:
                if not workspace_path_allowed(root, item.get("path")):
                    findings.append("logs.files.path")
                    break

    return sorted(set(findings))


def resolve_binary(plugin_root: Path | None = None) -> Path | None:
    """Locate the executable browsernerd binary across standard install locations."""
    root = (plugin_root or plugin_root_from_file()).resolve()
    candidates: list[Path] = [
        root / "bin" / "browsernerd",
        DEFAULT_PLUGIN_LINK / "bin" / "browsernerd",
    ]
    # If plugin lives inside <repo>/.agents/plugins/browsernerd, check <repo>/mcp-server/bin/.
    if len(root.parents) >= 3 and root.parents[0].name == "plugins" and root.parents[1].name == ".agents":
        candidates.append(root.parents[2] / "mcp-server" / "bin" / "browsernerd")

    seen: set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            continue

    which = shutil.which("browsernerd")
    if which:
        p = Path(which)
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def atomic_write_text(path: Path, content: str, mode: int = 0o644) -> None:
    """Write text atomically via sibling temp file, fsync, chmod, and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any, mode: int = 0o600) -> None:
    """Write formatted JSON atomically with private permissions by default."""
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    atomic_write_text(path, payload, mode=mode)


def load_trust_ledger(data_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load trusted-workspaces.json; returns empty dict if absent."""
    path = trust_ledger_path(data_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def save_trust_ledger(ledger: dict[str, dict[str, Any]], data_dir: Path | None = None) -> Path:
    """Atomically save trusted-workspaces.json with mode 0600."""
    d = ensure_private_dir(data_dir or resolve_data_dir(), 0o700)
    path = trust_ledger_path(d)
    atomic_write_json(path, ledger, mode=0o600)
    return path


def is_workspace_trusted(
    ws: str | Path, data_dir: Path | None = None
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify whether a workspace config matches its pinned SHA-256 trust entry.

    Returns ``(trusted, status, entry)`` where status is one of:
    ``"trusted"``, ``"untrusted"``, ``"drift"``, or ``"missing_config"``.
    """
    canon = canonical_workspace(ws)
    cfg = canon / ".browsernerd" / "config.yaml"
    if not cfg.is_file():
        return False, "missing_config", None
    ledger = load_trust_ledger(data_dir)
    entry = ledger.get(str(canon))
    if not entry:
        return False, "untrusted", None
    recorded = str(entry.get("config_sha256", "")).strip()
    if not recorded:
        return False, "untrusted", entry
    try:
        current = config_sha256(cfg)
    except OSError:
        return False, "untrusted", entry
    if current != recorded:
        return False, "drift", entry
    return True, "trusted", entry


def discover_value_env_keys(ws: str | Path) -> list[str]:
    """Discover referenced value_env key names (NEVER values) in a workspace."""
    canon = canonical_workspace(ws)
    keys: set[str] = set()

    example_env = canon / ".browsernerd" / "local.env.example"
    if example_env.is_file():
        try:
            keys.update(parse_env_file(example_env).keys())
        except OSError:
            pass

    fixtures_dir = canon / ".browsernerd" / "fixtures"
    if fixtures_dir.is_dir():
        scanned = 0
        for root_str, _dirs, files in os.walk(fixtures_dir):
            if scanned >= MAX_FIXTURE_FILES:
                break
            for fname in sorted(files):
                if scanned >= MAX_FIXTURE_FILES:
                    break
                lower = fname.lower()
                if not lower.endswith((".yaml", ".yml", ".json")):
                    continue
                fpath = Path(root_str) / fname
                scanned += 1
                try:
                    if fpath.stat().st_size > MAX_FIXTURE_BYTES:
                        continue
                    content = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if lower.endswith(".json"):
                    for match in VALUE_ENV_JSON_RE.finditer(content):
                        keys.add(match.group(1))
                else:
                    for match in VALUE_ENV_YAML_RE.finditer(content):
                        keys.add(match.group(1))

    return sorted(keys)


def read_machine_isolated_display(cfg_path: Path) -> bool | None:
    """Return browser.isolated_display from an existing machine.yaml, or None if unset."""
    if not cfg_path.is_file():
        return None
    try:
        doc = _parse_yaml_subset(cfg_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    present, val = _get_nested(doc, "browser", "isolated_display")
    if not present or val is None:
        return None
    return val is True


def load_workspace_secrets(
    ws: str | Path, data_dir: Path | None = None
) -> tuple[dict[str, str], str | None, list[str]]:
    """Load inert secrets.env with per-key fallback from .browsernerd/local.env.

    Primary secrets.env wins per key; .browsernerd/local.env fills only keys
    missing (or empty) in secrets.env. Emits a hygiene warning whenever
    .browsernerd/local.env exists or permissions are too open. Warning strings
    never include secret values.
    """
    warnings: list[str] = []
    merged: dict[str, str] = {}
    primary_used = False
    primary = secrets_env_path(ws, data_dir)
    if primary.is_file():
        if is_mode_too_open(primary):
            warnings.append(
                f"secrets.env permissions ({file_mode_octal(primary)}) are too open; run: chmod 0600 {primary}"
            )
        try:
            parsed = parse_env_file(primary)
        except OSError as exc:
            warnings.append(f"failed to read primary secrets.env: {exc}")
            parsed = {}
        for k, v in parsed.items():
            if v != "":
                merged[k] = v
                primary_used = True

    fallback_filled: list[str] = []
    fallback = fallback_local_env_path(ws)
    if fallback.is_file():
        if is_mode_too_open(fallback):
            warnings.append(
                f"fallback local.env permissions ({file_mode_octal(fallback)}) are too open; run: chmod 0600 {fallback}"
            )
        try:
            fb_parsed = parse_env_file(fallback)
        except OSError as exc:
            warnings.append(f"failed to read fallback local.env: {exc}")
            fb_parsed = {}
        for k, v in fb_parsed.items():
            if v != "" and not merged.get(k):
                merged[k] = v
                fallback_filled.append(k)
        if fallback_filled:
            keys_label = ", ".join(sorted(fallback_filled))
            warnings.append(
                f"using in-workspace fallback {fallback} for key(s) [{keys_label}]; "
                f"move secrets to {primary} (chmod 0600) to reduce git/Docker leak risk"
            )
        else:
            warnings.append(
                f"in-workspace fallback {fallback} exists; remove it once all secrets live in {primary}"
            )

    if primary_used and fallback_filled:
        source = f"{primary} (+ fallback: {fallback})"
    elif primary_used:
        source = str(primary)
    elif fallback_filled:
        source = str(fallback)
    elif primary.is_file():
        source = str(primary)
    else:
        source = None
    return merged, source, warnings


def detect_display_tools() -> dict[str, Any]:
    """Probe platform display isolation prerequisites without spawning processes."""
    is_linux = sys.platform.startswith("linux")
    xvfb = shutil.which("Xvfb")
    openbox = shutil.which("openbox")
    chrome = (
        shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    missing: list[str] = []
    if is_linux:
        if not xvfb:
            missing.append("Xvfb")
        if not openbox:
            missing.append("openbox")
    return {
        "platform": sys.platform,
        "isolated_display_supported": is_linux,
        "isolated_display_available": bool(is_linux and xvfb and openbox),
        "xvfb": xvfb,
        "openbox": openbox,
        "chrome": chrome,
        "missing_display_deps": missing,
    }
