"""Agent implementations.

Agents expose a small, allow-listed tool surface. There is deliberately no
shell, filesystem-write or arbitrary-code tool.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import UploadedFile, User
from services import docker_workspace_service, file_service, workspace_service


class AgentError(Exception):
    pass


@dataclass
class AgentContext:
    session: AsyncSession
    user: User
    files: list = field(default_factory=list)


class BaseAgent:
    agent_type = "base"
    capabilities: list[str] = []
    description = ""

    async def execute(self, task: str, payload: Dict[str, Any], context: AgentContext) -> Dict[str, Any]:
        raise AgentError("This agent type is not implemented.")


class FileAgent(BaseAgent):
    agent_type = "file"
    capabilities = [
        "get_file_info",
        "list_files",
        "encode_base64",
        "decode_base64",
        "multimodal",
    ]
    description = "Inspects uploaded files and prepares base64 / multimodal payloads."

    async def _find_file(self, context: AgentContext, payload: Dict[str, Any]) -> UploadedFile:
        file_id = payload.get("file_id")
        filename = payload.get("filename")
        query = select(UploadedFile)
        if not context.user.is_admin:
            query = query.where(UploadedFile.owner_id == context.user.id)
        if file_id:
            try:
                import uuid

                query = query.where(UploadedFile.id == uuid.UUID(str(file_id)))
            except (ValueError, TypeError) as exc:
                raise AgentError("file_id must be a valid identifier.") from exc
        elif filename:
            query = query.where(UploadedFile.filename == str(filename))
        else:
            raise AgentError("Provide file_id or filename in the context.")
        result = await context.session.execute(query.order_by(UploadedFile.created_at.desc()))
        row = result.scalars().first()
        if row is None:
            raise AgentError("No matching uploaded file was found for this account.")
        return row

    async def execute(self, task: str, payload: Dict[str, Any], context: AgentContext) -> Dict[str, Any]:
        operation = str(payload.get("task_type") or "get_file_info")

        if operation == "list_files":
            query = select(UploadedFile).order_by(UploadedFile.created_at.desc())
            if not context.user.is_admin:
                query = query.where(UploadedFile.owner_id == context.user.id)
            result = await context.session.execute(query)
            rows = list(result.scalars().all())
            return {
                "task": task,
                "task_type": operation,
                "file_count": len(rows),
                "files": [
                    {
                        "file_id": str(row.id),
                        "filename": row.filename,
                        "content_type": row.content_type,
                        "file_size": row.file_size,
                    }
                    for row in rows
                ],
            }

        row = await self._find_file(context, payload)
        path = file_service.resolve_stored_path(row.stored_name)
        if path is None:
            raise AgentError("The stored file is missing on disk.")

        if operation == "get_file_info":
            return {
                "task": task,
                "task_type": operation,
                "file_id": str(row.id),
                "filename": row.filename,
                "content_type": row.content_type,
                "file_size": row.file_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "uploaded_at": row.created_at.isoformat(),
            }

        if operation in {"encode_base64", "multimodal"}:
            if row.file_size > 5 * 1024 * 1024:
                raise AgentError("Files larger than 5 MB cannot be returned inline.")
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            if operation == "multimodal":
                return {
                    "task": task,
                    "task_type": operation,
                    "file_id": str(row.id),
                    "content_type": row.content_type,
                    "data_url": f"data:{row.content_type};base64,{encoded}",
                }
            return {
                "task": task,
                "task_type": operation,
                "file_id": str(row.id),
                "content_type": row.content_type,
                "encoding": "base64",
                "data": encoded,
            }

        if operation == "decode_base64":
            raw = payload.get("data")
            if not isinstance(raw, str) or not raw.strip():
                raise AgentError("decode_base64 needs a base64 'data' string.")
            try:
                decoded = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise AgentError("The supplied data is not valid base64.") from exc
            preview: Optional[str]
            try:
                preview = decoded[:500].decode("utf-8")
            except UnicodeDecodeError:
                preview = None
            return {
                "task": task,
                "task_type": operation,
                "byte_length": len(decoded),
                "sha256": hashlib.sha256(decoded).hexdigest(),
                "text_preview": preview,
            }

        raise AgentError(f"Unsupported file-agent operation '{operation}'.")


class CodingAgent(BaseAgent):
    agent_type = "coding"
    capabilities = [
        "create_file",
        "read_file",
        "list_workspace",
        "run_command",
    ]
    description = "Creates and tests small projects in a per-user isolated workspace."

    async def execute(self, task: str, payload: Dict[str, Any], context: AgentContext) -> Dict[str, Any]:
        operation = str(payload.get("task_type") or "list_workspace")
        workspace = workspace_service.user_workspace(str(context.user.id))

        if operation == "create_file":
            relative = str(payload.get("path") or "")
            content = str(payload.get("content") or "")
            if not relative:
                raise AgentError("create_file needs a 'path'.")
            target = workspace_service.write_text(workspace, relative, content)
            return {
                "task": task,
                "task_type": operation,
                "path": str(target.relative_to(workspace)).replace("\\", "/"),
                "bytes": len(content.encode("utf-8")),
            }

        if operation == "create_directory":
            relative = str(payload.get("path") or "")
            if not relative:
                raise AgentError("create_directory needs a 'path'.")
            target = workspace_service.create_directory(workspace, relative)
            return {
                "task": task,
                "task_type": operation,
                "path": str(target.relative_to(workspace)).replace("\\", "/"),
            }

        if operation == "read_file":
            relative = str(payload.get("path") or "")
            if not relative:
                raise AgentError("read_file needs a 'path'.")
            content = workspace_service.read_text(workspace, relative)
            return {"task": task, "task_type": operation, "path": relative, "content": content}

        if operation == "list_workspace":
            return {
                "task": task,
                "task_type": operation,
                "files": workspace_service.list_files(workspace),
            }

        if operation == "run_command":
            command = str(payload.get("command") or "")
            if not command.strip():
                raise AgentError("run_command needs a 'command'.")
            timeout = int(payload.get("timeout") or 120)
            code, stdout, stderr = workspace_service.run_command(workspace, command, timeout=timeout)
            return {
                "task": task,
                "task_type": operation,
                "command": command,
                "exit_code": code,
                "stdout": stdout,
                "stderr": stderr,
            }

        if operation == "run_container":
            command = str(payload.get("command") or "")
            if not command.strip():
                raise AgentError("run_container needs a 'command'.")
            image = str(payload.get("image") or "python:3.12-slim")
            network = bool(payload.get("network", False))
            timeout = int(payload.get("timeout") or 300)
            code, stdout, stderr = docker_workspace_service.run_in_container(
                workspace, command, image=image, timeout=timeout, network=network
            )
            return {
                "task": task,
                "task_type": operation,
                "command": command,
                "exit_code": code,
                "stdout": stdout,
                "stderr": stderr,
            }

        raise AgentError(f"Unsupported coding-agent operation '{operation}'.")


_AGENTS = {FileAgent.agent_type: FileAgent(), CodingAgent.agent_type: CodingAgent()}


def agent_types() -> list[str]:
    return sorted(_AGENTS)


def get_agent(agent_type: str) -> Optional[BaseAgent]:
    return _AGENTS.get(agent_type)
