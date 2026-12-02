"""End-to-end NVIDIA NIM validation against a mock NIM endpoint.

Covers Bearer auth, account scoped discovery, streaming, model switching,
admin enable/disable/delete, truthful failure, and key masking.

    python scripts/nvidia_integration_test.py \
        --base-url http://127.0.0.1 \
        --mock-base http://host.docker.internal:18555/v1 \
        --mock-control http://127.0.0.1:18555 \
        --email you@example.com --password '...'

The mock must be running (scripts/mock_nvidia_server.py) and reachable from the
backend container. Test data is left for UI inspection; delete it afterwards.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys

import httpx

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"PASS  {name}")
    else:
        FAILED.append(f"{name}: {detail}")
        print(f"FAIL  {name}  {detail}")


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        name, data = "message", ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            try:
                events.append((name, json.loads(data)))
            except ValueError:
                pass
    return events


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1")
    parser.add_argument("--mock-base", default="http://host.docker.internal:18555/v1")
    parser.add_argument("--mock-control", default="http://127.0.0.1:18555")
    parser.add_argument("--mock-key", default="nvapi-mock-key")
    parser.add_argument("--email", default=f"nvidia-test-{secrets.token_hex(4)}@example.com")
    parser.add_argument("--password", default=secrets.token_urlsafe(20))
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    client = httpx.Client(base_url=base, timeout=httpx.Timeout(180, connect=10))
    control = httpx.Client(base_url=args.mock_control.rstrip("/"), timeout=10)

    signup = client.post("/auth/signup", json={"email": args.email, "password": args.password})
    check("administrator account created", signup.status_code == 201, signup.text[:300])
    if signup.status_code != 201:
        return 1
    token = signup.json()["access_token"]
    check("first account is admin", signup.json()["user"]["is_admin"] is True)

    print("\n== Startup without Ollama ==")
    providers = client.get("/api/providers", headers=auth(token)).json()["providers"]
    check("fresh workspace has no provider connections", providers == [], str(providers))
    models = client.get("/api/models", headers=auth(token)).json()["models"]
    check("fresh workspace has an empty model registry", models == [], str(models))

    catalog = client.get("/api/providers/catalog", headers=auth(token)).json()["providers"]
    nvidia_spec = next((item for item in catalog if item["type"] == "nvidia"), None)
    check("NVIDIA NIM is a first-class provider type", nvidia_spec is not None, str(catalog))
    check("NVIDIA uses the official NIM base URL", nvidia_spec["default_base_url"] == "https://integrate.api.nvidia.com/v1")
    check("NVIDIA requires an API key", nvidia_spec["requires_api_key"] is True)
    check("NVIDIA advertises discovery and streaming", nvidia_spec["supports_model_discovery"] and nvidia_spec["supports_streaming"])

    print("\n== Add NVIDIA connection ==")
    created = client.post(
        "/api/providers",
        headers=auth(token),
        json={
            "name": "nvidia-nim",
            "provider_type": "nvidia",
            "display_name": "NVIDIA NIM (mock)",
            "base_url": args.mock_base,
            "api_key": args.mock_key,
            "is_enabled": True,
            "is_default": True,
            "category": "external",
            "extra_config": {"auth_method": "bearer"},
        },
    )
    check("NVIDIA connection can be added", created.status_code == 201, created.text[:300])
    if created.status_code != 201:
        return 1
    provider = created.json()["provider"]
    check("credential is reported as set", provider["api_key_set"] is True)
    check("no key material is returned", provider["api_key_preview"] == "••••••••" and args.mock_key not in created.text)

    tested = client.post(
        "/api/providers/nvidia-nim/test?check_chat=true", headers=auth(token)
    )
    result = tested.json().get("result", {}) if tested.status_code == 200 else {}
    check("NVIDIA connection test succeeds", result.get("ok") is True, str(result))
    check("real chat completion verified", result.get("chat_ok") is True, str(result))
    check(
        "chat test picks a small model instead of the 340B one",
        result.get("chat_model") == "meta/llama-3.1-8b-instruct",
        str(result.get("chat_model")),
    )
    state = control.get("/_control/state").json()
    check("backend sent the API key as a Bearer token", state.get("last_auth_ok") is True, str(state))

    discovered = client.post("/api/providers/nvidia-nim/discover", headers=auth(token))
    check("NVIDIA discovery succeeds", discovered.status_code == 200, discovered.text[:300])
    rows = discovered.json().get("models", []) if discovered.status_code == 200 else []
    ids = {row["model_id"] for row in rows}
    expected = {
        "meta/llama-3.1-8b-instruct",
        "nvidia/nemotron-4-340b-instruct",
        "moonshotai/kimi-k2-instruct",
    }
    check("discovery returns exactly the account's model IDs", ids == expected, str(ids))
    check("discovery returns no hardcoded extras", len(ids) == 3, str(ids))

    registry = client.get("/api/models", headers=auth(token)).json()
    check("discovered models enter the chat registry", registry["model_count"] == 3, str(registry))

    print("\n== Streaming and model switching ==")
    conversation = client.post(
        "/api/conversations",
        headers=auth(token),
        json={"title": "NVIDIA test", "provider": "nvidia-nim", "model": "moonshotai/kimi-k2-instruct"},
    ).json()["conversation"]
    conversation_id = conversation["id"]

    payload = {
        "conversation_id": conversation_id,
        "provider": "nvidia-nim",
        "model": "moonshotai/kimi-k2-instruct",
        "content": "Say hello from the first model.",
        "stream": True,
        "client_message_id": "nvidia-1",
    }
    with client.stream("POST", "/api/chat/stream", json=payload, headers=auth(token)) as response:
        body = "".join(response.iter_text())
    events = parse_sse(body)
    names = [name for name, _ in events]
    text = "".join(data.get("delta", "") for name, data in events if name == "delta")
    check("NVIDIA chat streams through SARA", "start" in names and "done" in names and "error" not in names, str(names))
    check("streamed NVIDIA content arrives", "NVIDIA MOCK moonshotai/kimi-k2-instruct" in text, text[:200])
    check("usage is reported", any(name == "usage" for name, _ in events), str(names))
    check("mock received the selected model", control.get("/_control/state").json().get("last_model") == "moonshotai/kimi-k2-instruct")

    switched = client.patch(
        f"/api/conversations/{conversation_id}",
        headers=auth(token),
        json={"model": "meta/llama-3.1-8b-instruct", "provider": "nvidia-nim"},
    )
    check("conversation can switch models", switched.status_code == 200 and switched.json()["conversation"]["model"] == "meta/llama-3.1-8b-instruct")

    payload.update(
        {
            "model": "meta/llama-3.1-8b-instruct",
            "content": "Say hello from the second model.",
            "client_message_id": "nvidia-2",
        }
    )
    with client.stream("POST", "/api/chat/stream", json=payload, headers=auth(token)) as response:
        body = "".join(response.iter_text())
    text = "".join(data.get("delta", "") for name, data in parse_sse(body) if name == "delta")
    check("switched model answers", "NVIDIA MOCK meta/llama-3.1-8b-instruct" in text, text[:200])
    check("backend used the switched model", control.get("/_control/state").json().get("last_model") == "meta/llama-3.1-8b-instruct")
    detail = client.get(f"/api/conversations/{conversation_id}", headers=auth(token)).json()["conversation"]
    check("both turns persisted", len(detail["messages"]) == 4, str(len(detail["messages"])))

    print("\n== Enable, disable, remove ==")
    disabled = client.patch(
        "/api/providers/nvidia-nim", headers=auth(token), json={"is_enabled": False}
    )
    check("administrator can disable a provider", disabled.status_code == 200 and disabled.json()["provider"]["is_enabled"] is False)
    check("disabled provider hides its models", client.get("/api/models", headers=auth(token)).json()["model_count"] == 0)
    enabled = client.patch(
        "/api/providers/nvidia-nim", headers=auth(token), json={"is_enabled": True}
    )
    check("administrator can re-enable a provider", enabled.status_code == 200 and enabled.json()["provider"]["is_enabled"] is True)
    check("re-enabled models return", client.get("/api/models", headers=auth(token)).json()["model_count"] == 3)

    first_model = next(row for row in rows if row["model_id"] == "nvidia/nemotron-4-340b-instruct")
    off = client.patch(
        f"/api/providers/nvidia-nim/models/{first_model['id']}",
        headers=auth(token),
        json={"is_enabled": False},
    )
    check("administrator can disable one model", off.status_code == 200 and off.json()["model"]["is_enabled"] is False)
    check("disabled model leaves the registry", client.get("/api/models", headers=auth(token)).json()["model_count"] == 2)

    bad_key = client.patch(
        "/api/providers/nvidia-nim", headers=auth(token), json={"api_key": "nvapi-wrong-key"}
    )
    check("key can be rotated", bad_key.status_code == 200)
    failed = client.post("/api/providers/nvidia-nim/test", headers=auth(token)).json()["result"]
    check("wrong key reports a truthful failure", failed["ok"] is False, str(failed))
    restored = client.patch(
        "/api/providers/nvidia-nim", headers=auth(token), json={"api_key": args.mock_key}
    )
    check("key can be restored", restored.status_code == 200)

    control.post(
        "/_control/models",
        json={"models": ["meta/llama-3.1-8b-instruct", "nvidia/nemotron-4-340b-instruct"]},
    )
    refreshed = client.post("/api/providers/nvidia-nim/discover", headers=auth(token))
    check("re-discovery refreshes the real list", refreshed.status_code == 200 and refreshed.json()["model_count"] == 2)
    registry_ids = {row["id"] for row in client.get("/api/models", headers=auth(token)).json()["models"]}
    check("model removed by the account disappears", "moonshotai/kimi-k2-instruct" not in registry_ids, str(registry_ids))

    temporary = client.post(
        "/api/providers",
        headers=auth(token),
        json={"name": "nvidia-temp", "provider_type": "nvidia", "api_key": args.mock_key},
    )
    check("a second NVIDIA connection can be added", temporary.status_code == 201, temporary.text[:200])
    removed = client.delete("/api/providers/nvidia-temp", headers=auth(token))
    check("administrator can remove a connection", removed.status_code == 204)
    names_now = {row["name"] for row in client.get("/api/providers", headers=auth(token)).json()["providers"]}
    check("removed connection is gone", "nvidia-temp" not in names_now and "nvidia-nim" in names_now, str(names_now))

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for failure in FAILED:
        print(f"  FAILED: {failure}")
    print(f"\nTEST_ACCOUNT={args.email}")
    print(f"TEST_PASSWORD={args.password}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
