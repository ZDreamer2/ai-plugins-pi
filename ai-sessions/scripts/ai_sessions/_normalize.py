"""Deterministic normalization for timestamps, workspaces, prompts, tools, and shell commands."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

NORMALIZER_VERSION = "1"

_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_ADDITIONAL_META_RE = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.DOTALL)
_PI_SKILL_RE = re.compile(
    r'^\s*<skill\s+name="([^"]+)"(?:\s+location="([^"]*)")?[^>]*>(.*?)</skill>\s*',
    re.DOTALL,
)
_SLASH_CMD_RE = re.compile(r"^(?:/skill:|/|\$)([a-zA-Z0-9_:\-]+)(?:\s+(.*))?$", re.DOTALL)

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ABS_PATH_RE = re.compile(r"(?<!\w)/(?:home|tmp|var|etc|usr|opt|mnt|Users)/[^\s'\"`)\]>]+")
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{16,}\b")
_ISSUE_DIR_RE = re.compile(r"\b\d{4,6}-[A-Za-z0-9_\-]+\b")
_NUM_RE = re.compile(r"(?<!\w)#?\d{2,}\b")
_WS_RE = re.compile(r"\s+")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")

_TWO_TOKEN_EXECUTABLES = frozenset(
    {"git", "docker", "kubectl", "npm", "npx", "pnpm", "yarn", "cargo", "go", "pip", "uv", "php", "python", "python3"}
)

_AGY_TOOL_MAP: dict[str, tuple[str, str]] = {
    "read_file": ("read", "file.read"),
    "view_file": ("read", "file.read"),
    "edit_file": ("edit", "file.edit"),
    "write_file": ("write", "file.write"),
    "run_command": ("shell", "shell.execute"),
    "search_web": ("search_web", "web"),
    "invoke_subagent": ("invoke_subagent", "agent.spawn"),
    "define_subagent": ("define_subagent", "agent.other"),
    "manage_subagents": ("manage_subagents", "agent.other"),
    "send_message": ("send_message", "agent.message"),
    "swarm": ("swarm", "agent.spawn"),
    "run_workflow": ("run_workflow", "agent.spawn"),
    "ask_question": ("ask_question", "question"),
    "update_steps": ("update_steps", "task"),
    "manage_task": ("manage_task", "task"),
    "schedule": ("schedule", "task"),
    "list_resources": ("list_resources", "mcp"),
    "read_resource": ("read_resource", "mcp"),
}

_PI_TOOL_MAP: dict[str, tuple[str, str]] = {
    "read": ("read", "file.read"),
    "edit": ("edit", "file.edit"),
    "write": ("write", "file.write"),
    "bash": ("shell", "shell.execute"),
    "grep": ("grep", "search"),
    "find": ("find", "search"),
    "ls": ("ls", "file.list"),
    "subagent": ("subagent", "agent.spawn"),
    "subagents_enable": ("subagents_enable", "agent.other"),
    "ask_user_question": ("ask_question", "question"),
    "web_enable": ("web_enable", "web"),
    "web_search": ("web_search", "web"),
    "web_fetch": ("web_fetch", "web"),
}

_MCP_CAPABILITY_MAP: dict[str, str] = {
    "pi_spawn": "agent.spawn",
    "pi_prompt": "agent.message",
    "pi_wait": "agent.wait",
    "pi_close": "agent.close",
    "pi_abort": "agent.close",
    "pi_status": "agent.other",
    "pi_list": "agent.other",
}


@dataclass(frozen=True)
class ExtractedSkill:
    """Skill block extracted from a Pi prompt wrapper."""

    name: str
    location: str | None
    content_hash: str
    removed_chars: int


@dataclass(frozen=True)
class PromptNormalization:
    """Normalized forms of a user prompt."""

    clean_text: str
    normalized_text: str
    normalized_hash: str
    template_text: str
    template_hash: str
    removed_chars: int
    extraction_method: str
    extracted_skills: tuple[ExtractedSkill, ...] = ()


@dataclass(frozen=True)
class ShellCommandInfo:
    """Parsed shell command metadata."""

    executable: str | None
    command_head: str | None
    normalized_command: str
    command_hash: str


def sha256_hex(text: str) -> str:
    """Return hex SHA-256 digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def now_ms() -> int:
    """Current UTC timestamp in integer milliseconds."""
    return int(time.time() * 1000)


def parse_timestamp_ms(value: Any) -> tuple[int | None, int | None]:
    """Parse ISO-8601 string, SQLite datetime, or numeric epoch into (utc_ms, tz_offset_min)."""
    if value is None or value == "":
        return None, None
    if isinstance(value, (int, float)):
        num = int(value)
        if num > 10_000_000_000_000:  # nanoseconds
            return num // 1_000_000, None
        if num > 10_000_000_000:  # milliseconds
            return num, None
        return num * 1000, None
    if not isinstance(value, str):
        return None, None
    raw = value.strip()
    if not raw:
        return None, None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
                return int(dt.timestamp() * 1000), None
            except ValueError:
                continue
        return None, None
    tz_offset_min: int | None = None
    if dt.tzinfo is not None:
        offset = dt.utcoffset()
        if offset is not None:
            tz_offset_min = int(offset.total_seconds() // 60)
    else:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000), tz_offset_min


def parse_since_spec(spec: str | None, *, ref_ms: int | None = None) -> int | None:
    """Parse a relative window ('7d', '24h', '2w', 'all') or ISO date into UTC epoch ms."""
    if spec is None:
        return None
    raw = spec.strip().lower()
    if not raw or raw == "all":
        return None
    base_ms = ref_ms if ref_ms is not None else now_ms()
    match = re.fullmatch(r"(\d+)\s*([smhdw])", raw)
    if match:
        qty = int(match.group(1))
        unit = match.group(2)
        mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
        return base_ms - qty * mult * 1000
    ts, _ = parse_timestamp_ms(spec)
    if ts is not None:
        return ts
    raise ValueError(f"Unsupported time window specification: {spec!r}")


def uri_to_path(uri_or_path: str | None) -> str | None:
    """Convert a file:// URI or filesystem path into a normalized POSIX path string."""
    if not uri_or_path:
        return None
    raw = uri_or_path.strip()
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        raw = unquote(parsed.path)
    return os.path.normpath(raw) if raw else None


def normalize_workspace(
    path_or_uri: str | None,
    *,
    overrides: dict[str, str] | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Return (root_path, project_key, label) for a workspace path or file:// URI."""
    root_path = uri_to_path(path_or_uri)
    if not root_path or root_path == ".":
        return None, None, None
    if overrides and root_path in overrides:
        project_key = overrides[root_path]
    else:
        p = Path(root_path)
        project_key = p.name or root_path
    p = Path(root_path)
    parent_name = p.parent.name if p.parent and p.parent.name not in ("", "home", "Users") else None
    label = parent_name if parent_name and parent_name != project_key else p.name
    return root_path, project_key, label


def make_relative_path(raw_path: str | None, workspace_root: str | None) -> tuple[str | None, str | None]:
    """Resolve raw_path to (absolute_path, relative_path) against workspace_root when possible."""
    if not raw_path:
        return None, None
    cleaned = raw_path.strip()
    if cleaned.startswith("file://"):
        cleaned = uri_to_path(cleaned) or cleaned
    abs_path: str | None
    if os.path.isabs(cleaned):
        abs_path = os.path.normpath(cleaned)
    elif workspace_root:
        abs_path = os.path.normpath(os.path.join(workspace_root, cleaned))
    else:
        abs_path = None
    rel_path: str | None = None
    if abs_path and workspace_root:
        ws_norm = os.path.normpath(workspace_root)
        if abs_path == ws_norm:
            rel_path = "."
        elif abs_path.startswith(ws_norm + os.sep):
            rel_path = abs_path[len(ws_norm) + 1 :]
    elif not os.path.isabs(cleaned):
        rel_path = os.path.normpath(cleaned)
    return abs_path, rel_path


def _templateize(text: str) -> str:
    out = _UUID_RE.sub("<UUID>", text)
    out = _ABS_PATH_RE.sub("<PATH>", out)
    out = _ISSUE_DIR_RE.sub("<ISSUE>", out)
    out = _HEX_RE.sub("<HEX>", out)
    out = _NUM_RE.sub("<NUM>", out)
    return _WS_RE.sub(" ", out).strip()


def normalize_prompt(raw_text: str, *, harness: str) -> PromptNormalization:
    """Strip harness wrappers/skill boilerplate and compute normalized + template hashes."""
    original_len = len(raw_text)
    extracted_skills: list[ExtractedSkill] = []
    method = "raw"
    clean = raw_text

    if harness == "agy":
        m = _USER_REQUEST_RE.search(raw_text)
        if m:
            clean = m.group(1).strip()
            method = "agy_user_request"
        else:
            stripped = _ADDITIONAL_META_RE.sub("", raw_text).strip()
            if stripped != raw_text.strip():
                clean = stripped
                method = "agy_meta_strip"
            else:
                clean = raw_text.strip()
    elif harness == "pi":
        remaining = raw_text
        while True:
            m = _PI_SKILL_RE.match(remaining)
            if not m:
                break
            skill_name = m.group(1).strip()
            skill_loc = (m.group(2) or "").strip() or None
            skill_body = m.group(3)
            extracted_skills.append(
                ExtractedSkill(
                    name=skill_name,
                    location=skill_loc,
                    content_hash=sha256_hex(skill_body),
                    removed_chars=len(m.group(0)),
                )
            )
            remaining = remaining[m.end() :]
        if extracted_skills:
            clean = remaining.strip()
            method = "pi_skill_strip"
        else:
            clean = raw_text.strip()
    else:
        clean = raw_text.strip()

    removed_chars = max(0, original_len - len(clean))
    norm_text = _WS_RE.sub(" ", clean).strip().lower()
    tmpl_text = _templateize(norm_text)
    return PromptNormalization(
        clean_text=clean,
        normalized_text=norm_text,
        normalized_hash=sha256_hex(norm_text),
        template_text=tmpl_text,
        template_hash=sha256_hex(tmpl_text),
        removed_chars=removed_chars,
        extraction_method=method,
        extracted_skills=tuple(extracted_skills),
    )


def parse_slash_command(clean_text: str) -> tuple[str, str | None, str, str | None] | None:
    """Parse leading /cmd, /skill:cmd, or $cmd into (name, subcommand, raw_name, arguments)."""
    first_line = clean_text.strip().splitlines()[0] if clean_text.strip() else ""
    m = _SLASH_CMD_RE.match(first_line)
    if not m:
        return None
    raw_token = m.group(1)
    rest = (m.group(2) or "").strip()
    # Handle $forge:forge or /skill:forge -> canonical name 'forge'
    parts = [p for p in raw_token.split(":") if p]
    name = parts[-1] if parts else raw_token
    subcommand: str | None = None
    if rest:
        tokens = rest.split()
        # Capture up to 2 bare word subcommand tokens (e.g. 'chunk plan', 'drive build')
        sub_tokens: list[str] = []
        for tok in tokens[:2]:
            if re.fullmatch(r"[a-z][a-z0-9_\-]*", tok):
                sub_tokens.append(tok)
            else:
                break
        if sub_tokens:
            subcommand = " ".join(sub_tokens)
    args_full = clean_text.strip()[len(first_line.split()[0]) :].strip() or None
    return name, subcommand, raw_token, (args_full[:512] if args_full else None)


def unwrap_agy_arg(value: Any) -> Any:
    """Antigravity transcript.jsonl often stores JSON-encoded strings for arg values; unwrap safely."""
    if isinstance(value, str):
        s = value.strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except (json.JSONDecodeError, ValueError):
                return value
    return value


def classify_tool(
    harness: str,
    tool_name: str,
    args: dict[str, Any] | None = None,
) -> tuple[str | None, str, str]:
    """Return (tool_namespace, canonical_name, capability) for a tool call."""
    if harness == "agy":
        if tool_name == "call_mcp_tool" and args:
            server = unwrap_agy_arg(args.get("ServerName"))
            mcp_tool = unwrap_agy_arg(args.get("ToolName"))
            ns = str(server) if server else "mcp"
            canon = str(mcp_tool) if mcp_tool else tool_name
            cap = _MCP_CAPABILITY_MAP.get(canon, "mcp")
            return ns, canon, cap
        if tool_name in _AGY_TOOL_MAP:
            canon, cap = _AGY_TOOL_MAP[tool_name]
            return None, canon, cap
        return None, tool_name, "other"

    if harness == "pi":
        if tool_name in _PI_TOOL_MAP:
            canon, cap = _PI_TOOL_MAP[tool_name]
            return None, canon, cap
        return None, tool_name, "other"

    return None, tool_name, "other"


def parse_shell_command(command: str) -> ShellCommandInfo:
    """Extract executable, command_head, normalized_command, and hash from a shell string."""
    stripped = command.strip()
    executable: str | None = None
    command_head: str | None = None

    first_segment = re.split(r"(?:&&|\|\||;|\n|\|)", stripped, maxsplit=1)[0].strip()
    tokens: list[str]
    try:
        tokens = shlex.split(first_segment)
    except ValueError:
        tokens = first_segment.split()

    idx = 0
    while idx < len(tokens) and (_ENV_ASSIGN_RE.match(tokens[idx]) or tokens[idx] in ("env", "sudo", "time")):
        idx += 1

    if idx < len(tokens):
        raw_exe = tokens[idx].strip("'\"")
        executable = os.path.basename(raw_exe) or raw_exe
        command_head = executable
        if executable in _TWO_TOKEN_EXECUTABLES and idx + 1 < len(tokens):
            nxt = tokens[idx + 1]
            # Skip single-letter flags like -C <dir> for git
            if executable == "git" and nxt in ("-C", "--git-dir") and idx + 3 < len(tokens):
                nxt = tokens[idx + 3]
            if nxt and not nxt.startswith("-") and len(nxt) <= 32:
                command_head = f"{executable} {nxt}"
            elif executable in ("python", "python3") and nxt == "-m" and idx + 2 < len(tokens):
                command_head = f"{executable} -m {tokens[idx + 2]}"

    norm_cmd = _templateize(stripped)
    return ShellCommandInfo(
        executable=executable,
        command_head=command_head,
        normalized_command=norm_cmd,
        command_hash=sha256_hex(norm_cmd),
    )


def format_utc_iso(epoch_ms: int | None, tz_offset_min: int | None = None) -> str | None:
    """Format epoch ms as ISO-8601 string (preserving local offset when provided)."""
    if epoch_ms is None:
        return None
    tz = timezone(timedelta(minutes=tz_offset_min)) if tz_offset_min is not None else timezone.utc
    return datetime.fromtimestamp(epoch_ms / 1000.0, tz=tz).isoformat(timespec="seconds")
