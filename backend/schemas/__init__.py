"""Pydantic schemas.

Field names intentionally mirror the surviving frontend's TypeScript types.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Auth ---------------------------------------------------------------------------

class UserOut(ORMModel):
    id: UUID
    email: str
    name: Optional[str] = None
    picture_url: Optional[str] = None
    auth_provider: str = "password"
    has_password: bool = True
    is_admin: bool
    is_active: bool = True
    is_disabled: bool = False
    is_approved: bool = True
    created_at: Optional[datetime] = None


class UserEnvelope(BaseModel):
    user: UserOut


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: int
    user: Optional[UserOut] = None


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def _password_strength(cls, value: str) -> str:
        if value.strip() != value:
            raise ValueError("Password must not start or end with whitespace")
        return value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class SetPasswordRequest(BaseModel):
    """First password for an account that signed in with Google only."""

    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _password_strength(cls, value: str) -> str:
        if value.strip() != value:
            raise ValueError("Password must not start or end with whitespace")
        return value


# --- Providers ----------------------------------------------------------------------

class ProviderCatalogItemOut(BaseModel):
    type: str
    display_name: str
    default_base_url: Optional[str] = None
    requires_api_key: bool
    supports_model_discovery: bool
    supports_streaming: bool
    supports_vision: bool
    supports_tools: bool
    api_format: str
    default_category: Literal["local", "external", "auto"]
    supports_custom_paths: bool = False


class ProviderAdvancedOut(BaseModel):
    timeout_seconds: int = 60
    connect_timeout_seconds: int = 15
    max_retries: int = 3
    verify_tls: bool = True
    auth_method: str = "bearer"
    api_key_header: Optional[str] = None
    models_path: Optional[str] = None
    header_names: List[str] = []


class ProviderOut(BaseModel):
    id: UUID
    name: str
    provider_type: str
    display_name: Optional[str] = None
    base_url: Optional[str] = None
    is_enabled: bool
    is_default: bool
    source: str
    category: Literal["local", "external"]
    api_format: str
    advanced: ProviderAdvancedOut
    requires_api_key: bool
    api_key_set: bool
    api_key_preview: Optional[str] = None
    supports_model_discovery: bool
    supports_streaming: bool
    last_tested_at: Optional[datetime] = None
    last_test_ok: Optional[bool] = None
    last_test_message: Optional[str] = None
    last_success_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    model_count: int = 0
    credential_error: Optional[str] = None


class ProviderModelRowOut(BaseModel):
    id: UUID
    display_name: str
    context_length: Optional[int] = None
    max_output_tokens: Optional[int] = None
    capabilities: Dict[str, Any] = {}
    is_enabled: bool = True
    verification_status: Literal["unverified", "available", "unavailable"] = "unverified"
    last_verified_at: Optional[datetime] = None
    verification_message: Optional[str] = None
    discovered_at: Optional[datetime] = None


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    provider_type: str = Field(min_length=1, max_length=32)
    display_name: Optional[str] = Field(default=None, max_length=128)
    base_url: Optional[str] = Field(default=None, max_length=512)
    api_key: Optional[str] = None
    is_enabled: bool = True
    is_default: bool = False
    category: Optional[Literal["local", "external"]] = None
    extra_config: Dict[str, Any] = {}

    @field_validator("name")
    @classmethod
    def _slug(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("Connection name must not contain spaces")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: Optional[str]) -> Optional[str]:
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("Base URL must start with http:// or https://")
        return value.rstrip("/") if value else value


class ProviderUpdate(BaseModel):
    provider_type: Optional[str] = None
    display_name: Optional[str] = Field(default=None, max_length=128)
    base_url: Optional[str] = Field(default=None, max_length=512)
    api_key: Optional[str] = None
    is_enabled: Optional[bool] = None
    is_default: Optional[bool] = None
    category: Optional[Literal["local", "external"]] = None
    extra_config: Optional[Dict[str, Any]] = None

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: Optional[str]) -> Optional[str]:
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("Base URL must start with http:// or https://")
        return value.rstrip("/") if value else value


class ProviderModelUpdate(BaseModel):
    is_enabled: bool


class ProviderVerifyRequest(BaseModel):
    model_ids: Optional[List[str]] = None


class ConnectionTestResultOut(BaseModel):
    ok: bool
    provider: str
    latency_ms: int
    models_discovered: int
    message: str
    chat_ok: Optional[bool] = None
    chat_model: Optional[str] = None
    error: Optional[Dict[str, Any]] = None


class ConnectionTestResponse(BaseModel):
    result: ConnectionTestResultOut


# --- Models -------------------------------------------------------------------------

class ModelInfoOut(BaseModel):
    id: str
    provider: str
    provider_type: str
    display_name: str
    context_length: Optional[int] = None
    max_output_tokens: Optional[int] = None
    capabilities: Dict[str, Any] = {}
    verification_status: Literal["unverified", "available", "unavailable"] = "unverified"
    last_verified_at: Optional[datetime] = None
    discovered_at: Optional[datetime] = None
    is_recommended: bool = False


class ModelListResponse(BaseModel):
    model_count: int
    models: List[ModelInfoOut]


# --- Conversations ------------------------------------------------------------------

class MessageOut(BaseModel):
    id: UUID
    role: str
    content: str
    status: str = "complete"
    provider: Optional[str] = None
    model: Optional[str] = None
    usage: Dict[str, Any] = {}
    finish_reason: Optional[str] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    client_id: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


class ConversationSummaryOut(BaseModel):
    id: UUID
    title: str
    model: Optional[str] = None
    provider: Optional[str] = None
    project_id: Optional[UUID] = None
    message_count: int = 0
    preview: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ConversationOut(ConversationSummaryOut):
    messages: List[MessageOut] = []


class ConversationEnvelope(BaseModel):
    conversation: ConversationOut


class ConversationListResponse(BaseModel):
    conversations: List[ConversationSummaryOut]


class ConversationCreate(BaseModel):
    title: str = Field(default="New chat", max_length=255)
    provider: Optional[str] = None
    model: Optional[str] = None
    project_id: Optional[UUID] = None


class ConversationUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    provider: Optional[str] = None
    model: Optional[str] = None
    # Omitted leaves the project unchanged; an empty string moves it out of any project.
    project_id: Optional[str] = None


class ChatRequestMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    conversation_id: Optional[UUID] = None
    model: str
    provider: Optional[str] = None
    content: Optional[str] = None
    messages: List[ChatRequestMessage] = []
    system: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=200_000)
    stream: bool = True
    client_message_id: Optional[str] = Field(default=None, max_length=128)
    regenerate_message_id: Optional[UUID] = None
    edit_message_id: Optional[UUID] = None
    # Uploaded documents to retrieve context from for this turn.
    document_ids: List[UUID] = []


class VoiceSessionCreate(BaseModel):
    conversation_id: UUID
    model: str = Field(min_length=1, max_length=255)
    provider: Optional[str] = None
    transport: str = "browser"


class VoiceSessionOut(BaseModel):
    id: str
    conversation_id: UUID
    model: str
    provider: Optional[str] = None
    transport: str = "browser"
    started_at: datetime


class LiveTicketRequest(BaseModel):
    conversation_id: UUID


class LiveTicketOut(BaseModel):
    ticket: str
    expires_in: int


class LiveVoiceModelOut(BaseModel):
    id: str
    label: str
    recommended: bool = False


class LiveVoiceOptionsOut(BaseModel):
    models: List[LiveVoiceModelOut]
    selected_model: str
    voices: List[str]
    selected_voice: str


class LiveVoiceOptionsUpdate(BaseModel):
    model: Optional[str] = Field(default=None, max_length=255)
    voice: Optional[str] = Field(default=None, max_length=64)


class ChatResultOut(BaseModel):
    provider: str
    provider_name: str
    model: str
    content: str
    finish_reason: Optional[str] = None
    usage: Dict[str, Any] = {}
    latency_ms: Optional[int] = None


# --- Projects -----------------------------------------------------------------------

class ProjectOut(BaseModel):
    id: UUID
    name: str
    description: str = ""
    instructions: str = ""
    conversation_count: int = 0
    file_count: int = 0
    agent_count: int = 0
    created_at: datetime
    updated_at: datetime


class ProjectEnvelope(BaseModel):
    project: ProjectOut


class ProjectListResponse(BaseModel):
    projects: List[ProjectOut]


class ProjectCreate(BaseModel):
    name: str = Field(default="New project", max_length=255)
    description: str = ""
    instructions: str = ""


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    instructions: Optional[str] = None


# --- Agents -------------------------------------------------------------------------

class AgentOut(BaseModel):
    agent_id: str
    name: str
    description: str
    system_prompt: str
    created_at: datetime
    last_active: datetime
    capabilities: List[str] = []
    context: Dict[str, Any] = {}


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = ""
    system_prompt: str = ""


class AgentUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    system_prompt: Optional[str] = None


# --- Admin --------------------------------------------------------------------------

class AdminStatsOut(BaseModel):
    users: int
    pending_users: int
    disabled_users: int
    admins: int
    providers: int
    enabled_providers: int
    models: int
    agents: int


class AdminUserUpdate(BaseModel):
    is_approved: Optional[bool] = None
    is_disabled: Optional[bool] = None
    is_active: Optional[bool] = None
    is_admin: Optional[bool] = None


class AdminStatsResponse(BaseModel):
    stats: AdminStatsOut


class AdminUsersResponse(BaseModel):
    users: List[UserOut]
