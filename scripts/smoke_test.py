"""End-to-end smoke test for a running SARA AI deployment.

Exercises the real stack through Caddy, PostgreSQL and (if reachable) Ollama:

    python scripts/smoke_test.py --base-url http://127.0.0.1

Test accounts are created with random credentials. Run against a fresh deployment or
clean up afterwards; the script never prints tokens or passwords.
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


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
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
    parser.add_argument(
        "--with-ollama",
        action="store_true",
        help="Also exercise a local Ollama runtime. Off by default: cloud-only installs must pass without it.",
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    with httpx.Client(base_url=base, timeout=httpx.Timeout(300, connect=10)) as client:
        health = client.get("/healthz")
        ready = client.get("/readyz")
        check("healthz is 200", health.status_code == 200, str(health.status_code))
        check("readyz is 200 (database reachable)", ready.status_code == 200, ready.text[:200])
        check("frontend serves HTML", "text/html" in client.get("/").headers.get("content-type", ""))
        check("API docs reachable", client.get("/docs").status_code == 200)

        admin_email = f"sara-smoke-{secrets.token_hex(4)}@example.com"
        admin_password = secrets.token_urlsafe(24)
        signup = client.post("/auth/signup", json={"email": admin_email, "password": admin_password})
        check("first account becomes admin", signup.status_code == 201, signup.text[:300])
        if signup.status_code != 201:
            return 1
        admin_token = signup.json()["access_token"]
        check("signup user is administrator", signup.json()["user"]["is_admin"] is True)

        me = client.get("/auth/me", headers=auth(admin_token))
        check("authenticated /auth/me", me.status_code == 200)

        providers = client.get("/api/providers", headers=auth(admin_token)).json()["providers"]
        check("provider list readable", isinstance(providers, list))
        check("no provider is seeded at startup", providers == [], str(providers))

        ollama = next((p for p in providers if p["provider_type"] == "ollama"), None)
        if ollama is None and args.with_ollama:
            # Optional local runtime, exercised only on request. A cloud-only
            # deployment must pass without it.
            try:
                probe = httpx.get("http://127.0.0.1:11434/api/tags", timeout=2.0)
                probe.raise_for_status()
                reachable = True
            except Exception:
                reachable = False
            if reachable:
                created = client.post(
                    "/api/providers",
                    headers=auth(admin_token),
                    json={
                        "name": "ollama",
                        "provider_type": "ollama",
                        "base_url": "http://host.docker.internal:11434",
                        "category": "local",
                        "extra_config": {"auth_method": "none", "category": "local"},
                    },
                )
                check("optional Ollama connection can be added", created.status_code == 201, created.text[:300])
                ollama = created.json()["provider"] if created.status_code == 201 else None

        if ollama is None:
            print("SKIP  provider/chat checks: no AI provider configured (cloud-only startup)")
            print(f"\n{len(PASSED)} passed (provider/chat skipped without an Ollama runtime)")
            return 0 if not FAILED else 1

        tested = client.post(
            f"/api/providers/{ollama['name']}/test", params={"check_chat": "true"},
            headers=auth(admin_token),
        )
        result = tested.json().get("result", {}) if tested.status_code == 200 else {}
        check(
            "real provider connection test succeeds",
            tested.status_code == 200 and result.get("ok") is True,
            str(result),
        )
        check("provider reports a real chat completion", result.get("chat_ok") is True, str(result))

        discovered = client.post(
            f"/api/providers/{ollama['name']}/discover", headers=auth(admin_token)
        )
        check(
            "model discovery succeeds",
            discovered.status_code == 200 and discovered.json().get("model_count", 0) > 0,
            discovered.text[:300],
        )

        models_response = client.get("/api/models", headers=auth(admin_token)).json()
        models = models_response.get("models", [])
        check("model registry populated", len(models) > 0, str(models_response)[:200])
        chat_models = [m for m in models if "embed" not in m["id"].lower()]
        check("at least one chat-capable model", bool(chat_models))
        if not chat_models:
            return 1
        preferred = next(
            (m for m in chat_models if m["id"] in {"smollm2:135m", "smollm2:360m"}),
            next((m for m in chat_models if m["id"] == "qwen2.5:7b"), chat_models[0]),
        )

        conversation = client.post(
            "/api/conversations",
            headers=auth(admin_token),
            json={"title": "Smoke test", "provider": preferred["provider"], "model": preferred["id"]},
        )
        check("conversation created", conversation.status_code == 201, conversation.text[:300])
        conversation_id = conversation.json()["conversation"]["id"]

        payload = {
            "conversation_id": conversation_id,
            "model": preferred["id"],
            "provider": preferred["provider"],
            "content": "Reply with exactly: SARA ONLINE",
            "stream": True,
            "client_message_id": "smoke-1",
        }
        with client.stream(
            "POST", "/api/chat/stream", json=payload, headers=auth(admin_token)
        ) as response:
            check("chat stream returns 200", response.status_code == 200, str(response.status_code))
            check(
                "chat stream content type",
                response.headers.get("content-type", "").startswith("text/event-stream"),
                response.headers.get("content-type", ""),
            )
            body = "".join(response.iter_text())

        events = parse_sse(body)
        names = [name for name, _ in events]
        check("stream emits start/finish/done", {"start", "finish", "done"} <= set(names), str(names))
        streamed = "".join(data.get("delta", "") for name, data in events if name == "delta")
        check("stream delivers tokens", len(streamed.strip()) > 0, f"{len(streamed)} chars")
        check("no provider error event", "error" not in names, str(events)[:400])

        detail = client.get(
            f"/api/conversations/{conversation_id}", headers=auth(admin_token)
        ).json()["conversation"]
        check("conversation persisted two turns", len(detail["messages"]) == 2, str(len(detail["messages"])))
        check(
            "assistant response persisted",
            detail["messages"][-1]["content"].strip() == streamed.strip(),
        )
        check("assistant status complete", detail["messages"][-1]["status"] == "complete")

        upload = client.post(
            "/api/files/upload",
            headers=auth(admin_token),
            files={"file": ("smoke.txt", b"sara smoke file", "text/plain")},
        )
        check("file upload succeeds", upload.status_code == 201, upload.text[:300])
        file_info = upload.json() if upload.status_code == 201 else None
        if file_info:
            download = client.get(file_info["url"])
            check(
                "signed download returns content",
                download.status_code == 200 and download.content == b"sara smoke file",
                str(download.status_code),
            )
            check(
                "tampered download token rejected",
                client.get(file_info["url"].replace("token=", "token=x")).status_code == 403,
            )
            check(
                "file delete succeeds",
                client.delete(
                    f"/api/files/{file_info['file_id']}", headers=auth(admin_token)
                ).status_code == 204,
            )

        stats = client.get("/api/admin/stats", headers=auth(admin_token))
        check("admin stats available", stats.status_code == 200, stats.text[:200])

        member_email = f"sara-smoke-member-{secrets.token_hex(3)}@example.com"
        member_password = secrets.token_urlsafe(24)
        member_signup = client.post(
            "/auth/signup", json={"email": member_email, "password": member_password}
        )
        check(
            "second account requires approval",
            member_signup.status_code == 403
            and member_signup.json().get("detail", {}).get("status") == "pending_approval",
            member_signup.text[:200],
        )
        users = client.get("/api/admin/users", headers=auth(admin_token)).json()["users"]
        member = next((u for u in users if u["email"] == member_email), None)
        if member:
            approved = client.patch(
                f"/api/admin/users/{member['id']}",
                headers=auth(admin_token),
                json={"is_approved": True},
            )
            check("admin can approve a member", approved.status_code == 200)
            login = client.post(
                "/auth/login", json={"email": member_email, "password": member_password}
            )
            check("approved member can sign in", login.status_code == 200, login.text[:200])
            if login.status_code == 200:
                member_token = login.json()["access_token"]
                hidden = client.get(
                    f"/api/conversations/{conversation_id}", headers=auth(member_token)
                )
                check("member cannot read another user's conversation", hidden.status_code == 404)
                forbidden = client.get("/api/admin/stats", headers=auth(member_token))
                check("member is denied admin routes", forbidden.status_code == 403)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for failure in FAILED:
        print(f"  FAILED: {failure}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
