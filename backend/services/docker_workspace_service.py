"""Docker-isolated execution for coding-agent commands."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Tuple


def run_in_container(
    workspace: Path,
    command: str,
    *,
    image: str = "python:3.12-slim",
    timeout: int = 300,
    network: bool = False,
    cpus: str = "1",
    memory: str = "512m",
    cap_drop: bool = True,
) -> Tuple[int, str, str]:
    workspace.mkdir(parents=True, exist_ok=True)
    args = [
        "docker",
        "run",
        "--rm",
        "--cpus",
        cpus,
        "--memory",
        memory,
        "--pids-limit",
        "256",
        "-v",
        f"{workspace.resolve()}:/workspace",
        "-w",
        "/workspace",
    ]
    if cap_drop:
        args.extend(["--cap-drop", "ALL"])
    if not network:
        args.extend(["--network", "none"])
    args.extend([image, "sh", "-c", command])
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "", "Command timed out"
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"Container execution failed: {exc.__class__.__name__}"
    return (
        completed.returncode,
        (completed.stdout or "")[:50_000],
        (completed.stderr or "")[:50_000],
    )