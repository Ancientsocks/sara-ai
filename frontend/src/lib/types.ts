/** Types mirroring the FastAPI schemas exactly. */

export interface User {
  id: string;
  email: string;
  name?: string | null;
  picture_url?: string | null;
  auth_provider?: string;
  has_password?: boolean;
  is_admin: boolean;
  is_active?: boolean;
  is_disabled?: boolean;
  is_approved?: boolean;
  created_at?: string | null;
}

export interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  token_type: string;
  expires_in: number;
  user?: User | null;
}

export interface ApiEnvelope<T> {
  success: boolean;
  message: string;
  data: T;
}

export interface ModelCapabilities {
  vision?: boolean;
  tools?: boolean;
  embeddings?: boolean;
  source?: string;
  [key: string]: unknown;
}

export type ModelVerificationStatus = "unverified" | "available" | "unavailable";

export interface ModelInfo {
  id: string;
  provider: string;
  provider_type: string;
  display_name: string;
  context_length: number | null;
  max_output_tokens: number | null;
  capabilities: ModelCapabilities;
  verification_status?: ModelVerificationStatus;
  last_verified_at?: string | null;
  discovered_at: string | null;
  is_recommended?: boolean;
}

export interface ModelListResponse {
  model_count: number;
  models: ModelInfo[];
}

export interface LiveVoiceModel {
  id: string;
  label: string;
  recommended?: boolean;
}

export interface LiveVoiceOptions {
  models: LiveVoiceModel[];
  selected_model: string;
  voices: string[];
  selected_voice: string;
}

export interface ProviderCatalogItem {
  type: string;
  display_name: string;
  default_base_url: string | null;
  requires_api_key: boolean;
  supports_model_discovery: boolean;
  supports_streaming: boolean;
  supports_vision: boolean;
  supports_tools: boolean;
  api_format?: string;
  default_category?: "local" | "external" | "auto";
  supports_custom_paths?: boolean;
}

export interface ProviderAdvanced {
  timeout_seconds: number;
  connect_timeout_seconds: number;
  max_retries: number;
  verify_tls: boolean;
  auth_method: "bearer" | "header" | "none" | string;
  api_key_header: string | null;
  models_path: string | null;
  header_names: string[];
}

export interface Provider {
  id: string;
  name: string;
  provider_type: string;
  display_name: string | null;
  base_url: string | null;
  is_enabled: boolean;
  is_default: boolean;
  source: "env" | "database" | string;
  category: "local" | "external";
  api_format: string;
  advanced: ProviderAdvanced;
  requires_api_key: boolean;
  api_key_set: boolean;
  api_key_preview: string | null;
  supports_model_discovery: boolean;
  supports_streaming: boolean;
  last_tested_at: string | null;
  last_test_ok: boolean | null;
  last_test_message: string | null;
  last_success_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  model_count?: number;
  credential_error?: string;
}

export interface ConnectionTestResult {
  ok: boolean;
  provider: string;
  latency_ms: number;
  models_discovered: number;
  message: string;
  chat_ok: boolean | null;
  chat_model: string | null;
  error: Record<string, unknown> | null;
}

export interface ProviderDetail extends Provider {
  models: ProviderModelRow[];
}

export interface ProviderModelRow {
  id: string;
  model_id: string;
  display_name: string;
  context_length: number | null;
  max_output_tokens: number | null;
  capabilities: ModelCapabilities;
  is_enabled: boolean;
  verification_status: ModelVerificationStatus;
  last_verified_at: string | null;
  verification_message: string | null;
  discovered_at: string | null;
}

export interface ChatUsage {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
}

export interface ChatResult {
  provider: string;
  provider_name: string;
  model: string;
  content: string;
  finish_reason: string | null;
  usage: ChatUsage;
  latency_ms: number | null;
}

export interface Agent {
  agent_id: string;
  project_id?: string | null;
  name: string;
  description: string;
  system_prompt: string;
  created_at: string;
  last_active: string;
  capabilities: string[];
  context: Record<string, unknown>;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  instructions: string;
  conversation_count: number;
  file_count: number;
  agent_count: number;
  created_at: string;
  updated_at: string;
}

export interface FileInfo {
  file_id: string;
  filename: string;
  content_type: string;
  file_size: number;
  url: string;
  uploaded_at: string;
  has_text?: boolean;
  text_chars?: number;
  extraction_message?: string | null;
  extraction_method?: string | null;
  page_count?: number | null;
}

export interface AdminStats {
  users: number;
  pending_users: number;
  disabled_users: number;
  admins: number;
  providers: number;
  enabled_providers: number;
  models: number;
  agents: number;
}

export interface ChatRequestMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface StreamStartMeta {
  provider: string;
  model: string;
}
