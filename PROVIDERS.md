# Providers

## Supported connection types

| Type | Default base URL | Discovery | Auth | Category |
|---|---|---|---|---|
| `ollama` | `http://localhost:11434` | `GET /api/tags` | none | local |
| `openai` | `https://api.openai.com/v1` | `GET /models` | Bearer | external |
| `nvidia` (NIM) | `https://integrate.api.nvidia.com/v1` | `GET /models` | Bearer | external |
| `openrouter` | `https://openrouter.ai/api/v1` | `GET /models` | Bearer | external |
| `groq` | `https://api.groq.com/openai/v1` | `GET /models` | Bearer | external |
| `together` | `https://api.together.xyz/v1` | `GET /models` | Bearer | external |
| `cerebras` | `https://api.cerebras.ai/v1` | `GET /models` | Bearer | external |
| `deepseek` | `https://api.deepseek.com/v1` | `GET /models` | Bearer | external |
| `mistral` | `https://api.mistral.ai/v1` | `GET /models` | Bearer | external |
| `anthropic` | `https://api.anthropic.com/v1` | `GET /models` | `x-api-key` + version header | external |
| `google` (Gemini) | `https://generativelanguage.googleapis.com/v1beta` | `GET /models` | API key | external |
| `custom` | required | `GET {base}/models` (optional override) | configurable | auto |

Vendors with an OpenAI-compatible surface share one adapter; Anthropic and Gemini have
protocol-specific adapters. Base URLs and timeouts can be edited per connection.

**Cloud-only is a supported default.** SARA creates no provider at startup, never probes
Ollama, and never pulls a model. A fresh workspace starts empty and works with NVIDIA NIM
or any other hosted provider; Ollama is an optional connection an administrator adds only
if models already exist locally.

## Adding a connection

**Connections → Add connection** (administrators only):

1. Choose Local or External and a provider type.
2. Set a display name; the underlying unique name is derived from it.
3. Confirm the base URL, paste the API key if required.
4. Optionally expand advanced settings:
   - request/connect timeouts, retries, TLS verification (on by default);
   - auth style (`bearer`, custom header, or none) and header name;
   - a custom model-list path;
   - extra request headers (only names are returned by the API; values are never exposed).
     Put provider credentials in the API key field, which is encrypted at rest.
5. Save, then **Test connection**. Use the chat check variant to verify a real completion.

## Truthful discovery

- Models come only from the provider's response (`/models`, `/api/tags`, Gemini `models`).
  Nothing is hardcoded and nothing is seeded at startup.
- Re-running discovery replaces the connection's model list with the endpoint's current
  response: models that are no longer returned are removed from the registry.
- `Test connection` reports success only after a real HTTP response. A provider that is
  unreachable, returns an error, or yields an empty completion is reported as failing.
- Discovery failures leave previously discovered models untouched; the error is surfaced in
  the UI.
- Providers without a discovery endpoint can still be used through `custom` if you supply a
  reachable models path — otherwise the model list stays empty and the UI says so.
- Each discovered model can be disabled without deleting the provider.

## Credential handling

- Keys are encrypted with Fernet using `PROVIDER_CREDENTIAL_ENCRYPTION_KEY` and stored in
  `providers.api_key_encrypted`.
- The API returns only `api_key_set` and a fixed mask; no part of the key (not even a
  suffix) is sent to the browser. Editing with a blank key keeps the stored value.
- Deleting a connection removes its credential and discovered models (cascade).
- Keys are never written to logs, never returned in errors, and never included in backups
  unencrypted.

## Live voice provider

Live voice is separate from the text providers above. The browser streams 16 kHz PCM to
the backend, the backend relays it to a real-time provider, and 24 kHz PCM comes back.
`services/live_voice.py` defines the `LiveProvider` interface; `GeminiLiveProvider` is the
only implementation today. A second provider can be added without changing the route or
the browser protocol.

### Gemini Live (primary)

| Item | Value (December 2026) |
|---|---|
| Transport | Raw WebSocket, `BidiGenerateContent` (v1beta) |
| Input | 16-bit PCM, 16 kHz, mono |
| Output | 16-bit PCM, 24 kHz, mono |
| Models | `gemini-3.8-live` (GA, default), `gemini-3.8-live-extended-thinking` (GA, fallback) |
| Retiring | `gemini-live-2.5-flash-native-audio` retires 13 December 2026 |
| Voice | Prebuilt female voices: `Aoede` (default), `Kore`, `Leda`, `Zephyr` |
| Turn taking | Provider voice activity detection; `START_OF_ACTIVITY_INTERRUPTS` cancels SARA's answer |
| Free tier | Input and output "Free of charge" |
| Rate limits | Not published per model; view RPM, TPM and RPD in AI Studio for your project |
| Daily reset | Midnight Pacific time |
| Data use | Free tier: "used to improve our products". Paid tier: not used |
| Region | Not available in every country; check the Gemini API available-regions page |

SARA never switches to a paid API on its own. A 429 or an exhausted quota becomes a
visible message, and the session stops.

### Fallbacks that were evaluated

- **Browser Web Speech API** (already in SARA, the **Voice** button): free, no key, no
  server cost. It is sequential speech recognition and speech synthesis, not native
  speech-to-speech, so it has more latency and no true barge-in. It stays as the zero-key
  fallback.
- **Groq Whisper (STT) + free LLM + Gemini Flash TTS**: a valid sequential fallback, but it
  adds three network hops and a second key. It is not enabled because Gemini Live already
  covers the free path and the browser mode covers the no-key path.
- **Piper (local TTS)**: fully offline and free, but it needs a local install and a voice
  model, and it still needs a separate STT step. Not enabled for the same reason.

## Current verification status

| Provider | Status |
|---|---|
| Ollama (local) | Optional; **integration tested** against a running instance. Never installed, pulled or seeded automatically. |
| OpenAI | Implemented; **awaiting API key** |
| NVIDIA NIM | Adapter, discovery and streaming validated against a mock NIM endpoint (Bearer auth, `/v1/models`, SSE chat). **Awaiting a real NVIDIA API key** for a live account test. |
| OpenRouter, Groq, Together, Cerebras, DeepSeek, Mistral | Implemented via OpenAI-compatible adapter; **awaiting credentials** |
| Anthropic | Implemented (Messages API + SSE); **awaiting API key** |
| Google Gemini | Implemented (`streamGenerateContent`); **awaiting API key** |
| Gemini Live (voice) | Relay, tickets, persistence and error paths tested; **awaiting a Google API key** for real audio, interruption and reconnect tests |
| Custom OpenAI-compatible | Implemented; tested only against the local compatible endpoint used by Ollama |

No external provider has been claimed as working without a real key and a real request.
