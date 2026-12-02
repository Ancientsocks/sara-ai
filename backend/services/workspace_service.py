"""Per-user workspace helpers for coding agents.

This is a filesystem-level sandbox: each user gets a private directory, paths
are resolved and checked to prevent traversal, and commands run with a timeout.
It is intentionally conservative and does not execute arbitrary shell input.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import List, Tuple

from core.config import settings

ALLOWED_COMMANDS = {
    "python", "python3", "pip", "pip3", "node", "npm", "npx",
    "pytest", "git", "ls", "cat", "mkdir", "touch",
}


def workspace_root() -> Path:
    root = getattr(settings, "agent_workspace_root", None) or os.environ.get("AGENT_WORKSPACE_ROOT", "./agent_workspaces")
    path = Path(root).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def user_workspace(user_id: str) -> Path:
    path = (workspace_root() / str(user_id)).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_resolve(workspace: Path, relative: str) -> Path:
    if not relative or relative.strip() in {".", "./"}:
        return workspace
    candidate = (workspace / relative).resolve()
    try:
        candidate.relative_to(workspace)
    except ValueError as exc:
        raise ValueError("Path escapes the workspace.") from exc
    return candidate


def write_text(workspace: Path, relative: str, content: str) -> Path:
    target = safe_resolve(workspace, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def create_directory(workspace: Path, relative: str) -> Path:
    target = safe_resolve(workspace, relative)
    target.mkdir(parents=True, exist_ok=True)
    return target


def read_text(workspace: Path, relative: str, max_bytes: int = 100_000) -> str:
    target = safe_resolve(workspace, relative)
    if not target.is_file():
        raise FileNotFoundError(str(target))
    data = target.read_bytes()[:max_bytes]
    return data.decode("utf-8", errors="replace")


def list_files(workspace: Path) -> List[str]:
    files: List[str] = []
    for path in workspace.rglob("*"):
        if path.is_file():
            files.append(str(path.relative_to(workspace)).replace("\\\\", "/"))
    return sorted(files)


def run_command(workspace: Path, command: str, timeout: int = 120) -> Tuple[int, str, str]:
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        return 1, "", f"Invalid command: {exc}"
    if not parts:
        return 1, "", "Empty command."
    if parts[0] not in ALLOWED_COMMANDS:
        return 1, "", f"Command '{parts[0]}' is not allowed."
    try:
        completed = subprocess.run(
            parts,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout} seconds."
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"Command failed to start: {exc.__class__.__name__}"
    stdout = (completed.stdout or "")[:50_000]
    stderr = (completed.stderr or "")[:50_000]
    return completed.returncode, stdout, stderr