"""Focused live check: stopping a streamed reply persists a stopped message.

    python scripts/stop_generation_check.py --email you@example.com --password '...'
"""

import argparse
import sys
import time

import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--base-url", default="http://127.0.0.1")
parser.add_argument("--email", required=True)
parser.add_argument("--password", required=True)
parser.add_argument("--model", default="smollm2:135m")
args = parser.parse_args()

with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=httpx.Timeout(120, connect=10)) as client:
    login = client.post("/auth/login", json={"email": args.email, "password": args.password})
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    models = client.get("/api/models", headers=headers).json()["models"]
    provider = next(m["provider"] for m in models if m["id"] == args.model)
    conversation = client.post(
        "/api/conversations",
        headers=headers,
        json={"title": "Stop check", "provider": provider, "model": args.model},
    ).json()["conversation"]["id"]

    payload = {
        "conversation_id": conversation,
        "model": args.model,
        "content": "Write a 400-word story about a robot gardener.",
        "stream": True,
        "client_message_id": "stop-check",
    }
    deltas = 0
    with client.stream("POST", "/api/chat/stream", json=payload, headers=headers) as response:
        for line in response.iter_lines():
            if line.strip() == "event: delta":
                deltas += 1
                if deltas >= 3:
                    break

    status = None
    message = None
    for _ in range(40):
        time.sleep(0.5)
        detail = client.get(f"/api/conversations/{conversation}", headers=headers).json()["conversation"]
        message = detail["messages"][-1]
        status = message["status"]
        if status != "streaming":
            break

    print(f"deltas_seen={deltas}")
    print(f"assistant_status={status}")
    print(f"partial_chars={len(message['content']) if message else 0}")
    ok = status == "stopped" and message and len(message["content"]) > 0
    print("RESULT=" + ("PASS" if ok else "FAIL"))

    client.delete(f"/api/conversations/{conversation}", headers=headers)
    sys.exit(0 if ok else 1)
