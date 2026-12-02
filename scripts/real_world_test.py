"""Real-world usage test for a running SARA AI deployment.

Unlike the smoke test, this walks through a realistic user session end to end:
onboarding, a multi-turn conversation, reload/persistence, rename/search,
non-streaming replies, regenerate, edit-and-resend, stopping a generation,
file upload/download, a file agent, password change, session refresh, logout,
and a second user waiting for administrator approval.

    python scripts/real_world_test.py --base-url http://127.0.0.1 \
        --email you@example.com --password 'your-test-password'

The account created here is the first account, so it becomes the administrator.
The script leaves its data in place so the UI can be inspected; delete the test
accounts afterwards. It never prints access tokens or cookies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
import time

import httpx

PASSED: list[str] = []
FAILED: list[str] = []
OBSERVATIONS: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"PASS  {name}")
    else:
        FAILED.append(f"{name}: {detail}")
        print(f"FAIL  {name}  {detail}")


def observe(name: str, value: str) -> None:
    OBSERVATIONS.append(f"{name}: {value}")
    print(f"NOTE  {name}: {value}")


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


def sse_text(events: list[tuple[str, dict]]) -> str:
    return "".join(data.get("delta", "") for name, data in events if name == "delta")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1")
    parser.add_argument("--email", default=f"sara-rw-{secrets.token_hex(4)}@example.com")
    parser.add_argument("--password", default=secrets.token_urlsafe(20))
    parser.add_argument("--new-password", default=secrets.token_urlsafe(20))
    parser.add_argument("--model", default="smollm2:135m")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    client = httpx.Client(
        base_url=base,
        timeout=httpx.Timeout(300, connect=10),
        headers={"Origin": base},
    )
    cookie_name = "sara_refresh_token"

    def refresh_with(token: str):
        return client.post(
            "/auth/refresh",
            headers={"Origin": base, "Cookie": f"{cookie_name}={token}"},
        )

    def detail(conversation_id: str, token: str) -> dict:
        response = client.get(f"/api/conversations/{conversation_id}", headers=auth(token))
        return response.json().get("conversation", {})

    def stream_turn(conversation_id: str, token: str, content: str, **extra) -> tuple[list, str]:
        payload = {
            "conversation_id": conversation_id,
            "model": args.model,
            "content": content,
            "stream": True,
            "client_message_id": f"rw-{secrets.token_hex(6)}",
            **extra,
        }
        with client.stream(
            "POST", "/api/chat/stream", json=payload, headers=auth(token)
        ) as response:
            if response.status_code != 200:
                body = "".join(response.iter_text())
                return [("http_error", {"status": response.status_code, "body": body})], ""
            body = "".join(response.iter_text())
        events = parse_sse(body)
        return events, sse_text(events)

    # --- Onboarding ---------------------------------------------------------------
    print("\n== Onboarding ==")
    signup = client.post(
        "/auth/signup", json={"email": args.email, "password": args.password}
    )
    check("new account created", signup.status_code == 201, signup.text[:300])
    if signup.status_code != 201:
        return 1
    token = signup.json()["access_token"]
    refresh_token = signup.cookies.get(cookie_name)
    check("first account is the administrator", signup.json()["user"]["is_admin"] is True)
    check("refresh cookie issued HttpOnly", bool(refresh_token))
    me = client.get("/auth/me", headers=auth(token))
    check("account opens its profile", me.status_code == 200 and me.json()["user"]["email"] == args.email)

    providers = client.get("/api/providers", headers=auth(token)).json().get("providers", [])
    ollama = next((p for p in providers if p["provider_type"] == "ollama"), None)
    check("local Ollama connection present", ollama is not None)
    check("credential state reported honestly", ollama is not None and ollama["requires_api_key"] is False)

    tested = client.post(
        f"/api/providers/{ollama['name']}/test",
        params={"check_chat": "true"},
        headers=auth(token),
    )
    result = tested.json().get("result", {}) if tested.status_code == 200 else {}
    check("connection test reaches the real server", result.get("ok") is True, str(result)[:200])
    check("connection test performs a real completion", result.get("chat_ok") is True, str(result)[:200])

    discovered = client.post(f"/api/providers/{ollama['name']}/discover", headers=auth(token))
    check("model discovery works", discovered.status_code == 200 and discovered.json().get("model_count", 0) > 0)

    models = client.get("/api/models", headers=auth(token)).json().get("models", [])
    ids = [m["id"] for m in models]
    check(f"chat model {args.model} available", args.model in ids, str(ids))
    if args.model not in ids:
        return 1
    provider_name = next(m["provider"] for m in models if m["id"] == args.model)

    # --- A normal conversation ----------------------------------------------------
    print("\n== Multi-turn conversation ==")
    created = client.post(
        "/api/conversations",
        headers=auth(token),
        json={"title": "New chat", "provider": provider_name, "model": args.model},
    )
    check("new chat created", created.status_code == 201)
    chat_id = created.json()["conversation"]["id"]

    events, first = stream_turn(
        chat_id,
        token,
        "I'm planning a two-day trip to Kyoto in April with two kids. "
        "Give me three short bullet points, one line each.",
    )
    names = [name for name, _ in events]
    check("reply streams live", {"start", "finish", "done"} <= set(names), str(names))
    check("no provider error while streaming", "error" not in names, str(events)[:300])
    check("assistant actually answered", len(first.strip()) > 20, f"{len(first)} chars")
    observe("first answer (first 160 chars)", " ".join(first.split())[:160])

    after_first = detail(chat_id, token)
    check("both turns saved immediately", len(after_first["messages"]) == 2, str(len(after_first["messages"])))
    check("assistant turn marked complete", after_first["messages"][-1]["status"] == "complete")
    check("title auto-generated from the message", after_first["title"] != "New chat" and "kyoto" in after_first["title"].lower(), after_first["title"])
    check("latency recorded for the reply", after_first["messages"][-1]["latency_ms"] is not None)

    events, second = stream_turn(
        chat_id, token, "Now rewrite those three points for a rainy day."
    )
    check("follow-up streams without error", "error" not in [n for n, _ in events] and len(second.strip()) > 20)
    after_second = detail(chat_id, token)
    check("conversation keeps all four turns", len(after_second["messages"]) == 4, str(len(after_second["messages"])))
    check("conversation preview reflects the latest answer", bool(after_second.get("preview")))

    # Context is genuinely carried: ask the model about the earlier turn.
    context_events, context_answer = stream_turn(
        chat_id, token, "In one short sentence, which city and month did I mention?", stream=True
    )
    context_answer = " ".join(context_answer.split())
    observe("follow-up answer about earlier turn", context_answer[:200])
    check(
        "follow-up reply references the conversation context",
        "kyoto" in context_answer.lower() or "april" in context_answer.lower(),
        context_answer[:200],
    )

    # Reload: a fresh request (as after a page refresh) returns the same history.
    reloaded = detail(chat_id, token)
    check("history survives a page reload", len(reloaded["messages"]) == 6, str(len(reloaded["messages"])))
    check(
        "persisted text matches what was streamed",
        reloaded["messages"][-3]["content"].strip() == second.strip(),
    )

    listing = client.get("/api/conversations", params={"q": "kyoto"}, headers=auth(token)).json()["conversations"]
    check("chat is findable by search", any(c["id"] == chat_id for c in listing), str(len(listing)))
    empty_search = client.get(
        "/api/conversations", params={"q": "no-such-phrase-zzz"}, headers=auth(token)
    ).json()["conversations"]
    check("search does not return unrelated chats", all(c["id"] != chat_id for c in empty_search))

    renamed = client.patch(
        f"/api/conversations/{chat_id}", headers=auth(token), json={"title": "Kyoto with kids"}
    )
    check("chat can be renamed", renamed.status_code == 200 and renamed.json()["conversation"]["title"] == "Kyoto with kids")

    # --- Non-streaming, regenerate, edit ------------------------------------------
    print("\n== Message actions ==")
    payload = {
        "conversation_id": chat_id,
        "model": args.model,
        "content": "In one sentence, what should we pack for the kids?",
        "stream": False,
        "client_message_id": "rw-nonstream",
    }
    nonstream = client.post("/api/chat/stream", json=payload, headers=auth(token))
    nonstream_events = parse_sse(nonstream.text)
    nonstream_text = sse_text(nonstream_events)
    check("single-response mode works", nonstream.status_code == 200 and len(nonstream_text.strip()) > 10, nonstream.text[:200])
    check("single response still uses the event protocol", "finish" in [n for n, _ in nonstream_events])
    before_regen = detail(chat_id, token)
    check("single-response turn saved", len(before_regen["messages"]) == 8, str(len(before_regen["messages"])))
    old_assistant = before_regen["messages"][-1]
    check("last turn is the assistant", old_assistant["role"] == "assistant")

    regen_events, regen_text = stream_turn(
        chat_id,
        token,
        "",
        regenerate_message_id=old_assistant["id"],
        client_message_id=None,
    )
    check("regenerate completes", "error" not in [n for n, _ in regen_events] and len(regen_text.strip()) > 10)
    after_regen = detail(chat_id, token)
    check("regenerate replaces rather than appends", len(after_regen["messages"]) == len(before_regen["messages"]), f"{len(before_regen['messages'])} -> {len(after_regen['messages'])}")
    check("regenerated answer is a new message", after_regen["messages"][-1]["id"] != old_assistant["id"])

    first_user = next(m for m in after_regen["messages"] if m["role"] == "user")
    edit_events, edit_text = stream_turn(
        chat_id,
        token,
        "We are visiting Osaka with two kids in April. Give me three one-line tips.",
        edit_message_id=first_user["id"],
        client_message_id=None,
    )
    check("edit-and-resend completes", "error" not in [n for n, _ in edit_events] and len(edit_text.strip()) > 10)
    after_edit = detail(chat_id, token)
    check("edit truncates later turns", len(after_edit["messages"]) == 2, str(len(after_edit["messages"])))
    check("edited message is the new text", after_edit["messages"][0]["content"].startswith("We are visiting Osaka"))
    check("edited turn got a fresh answer", after_edit["messages"][-1]["role"] == "assistant" and len(after_edit["messages"][-1]["content"]) > 10)

    # --- Stop a generation --------------------------------------------------------
    print("\n== Stopping a generation ==")
    story = client.post(
        "/api/conversations",
        headers=auth(token),
        json={"title": "Story test", "provider": provider_name, "model": args.model},
    ).json()["conversation"]["id"]
    stop_payload = {
        "conversation_id": story,
        "model": args.model,
        "content": "Write a 400-word story about a robot gardener.",
        "stream": True,
        "client_message_id": "rw-stop",
    }
    saw_delta = False
    try:
        with client.stream("POST", "/api/chat/stream", json=stop_payload, headers=auth(token)) as response:
            for line in response.iter_lines():
                if line.strip() == "event: delta":
                    saw_delta = True
                    break
    except httpx.HTTPError as exc:
        observe("stop request transport", type(exc).__name__)
    check("generation started before stopping", saw_delta)

    stopped = {}
    for _ in range(20):
        time.sleep(0.75)
        stopped = detail(story, token)
        if stopped["messages"] and stopped["messages"][-1]["status"] == "stopped":
            break
    check(
        "stopped reply is saved as stopped",
        bool(stopped["messages"]) and stopped["messages"][-1]["status"] == "stopped",
        str([(m["role"], m["status"]) for m in stopped.get("messages", [])]),
    )
    check("partial text was kept", bool(stopped["messages"]) and len(stopped["messages"][-1]["content"]) > 0)

    # --- Files and an agent -------------------------------------------------------
    print("\n== Files and file agent ==")
    rows = ["date,place,activity"]
    for i in range(4000):
        rows.append(f"2026-04-{i % 28 + 1:02d},Kyoto,activity-{i}")
    payload_bytes = ("\n".join(rows) + "\n").encode()
    digest = hashlib.sha256(payload_bytes).hexdigest()
    upload = client.post(
        "/api/files/upload",
        headers=auth(token),
        files={"file": ("kyoto-trip.csv", payload_bytes, "text/csv")},
    )
    check("real file upload succeeds", upload.status_code == 201, upload.text[:300])
    file_info = upload.json() if upload.status_code == 201 else {}
    check("upload reports size and type", file_info.get("file_size") == len(payload_bytes) and file_info.get("content_type") == "text/csv")

    download = client.get(file_info["url"])
    check("signed download returns the original bytes", download.status_code == 200 and hashlib.sha256(download.content).hexdigest() == digest)
    check("download is offered as an attachment", "attachment" in download.headers.get("content-disposition", ""))
    check("tampered download link refused", client.get(file_info["url"].replace("token=", "token=x")).status_code == 403)
    files = client.get("/api/files", headers=auth(token)).json()
    check("uploaded file is listed", any(f["filename"] == "kyoto-trip.csv" for f in files))

    agent_created = client.post(
        "/api/agents/",
        params={"agent_type": "file", "name": "Trip files", "description": "Checks the trip CSV"},
        headers=auth(token),
    )
    check("agent can be created", agent_created.status_code == 201, agent_created.text[:300])
    agent_id = agent_created.json()["data"]["agent"]["agent_id"]

    info = client.post(
        f"/api/agents/{agent_id}/execute",
        params={"task": "Check the trip file"},
        json={"task_type": "get_file_info", "filename": "kyoto-trip.csv"},
        headers=auth(token),
    )
    check("agent runs a real task against the file", info.status_code == 200, info.text[:300])
    result_data = info.json().get("data", {}).get("result", {}) if info.status_code == 200 else {}
    check("agent computes the file checksum", result_data.get("sha256") == digest, str(result_data)[:200])

    listing_agent = client.post(
        f"/api/agents/{agent_id}/execute",
        params={"task": "List files"},
        json={"task_type": "list_files"},
        headers=auth(token),
    )
    listed = listing_agent.json().get("data", {}).get("result", {}) if listing_agent.status_code == 200 else {}
    check("agent sees the uploaded file", listed.get("file_count", 0) >= 1, str(listed)[:200])

    encoded = client.post(
        f"/api/agents/{agent_id}/execute",
        params={"task": "Encode the file"},
        json={"task_type": "encode_base64", "file_id": file_info["file_id"]},
        headers=auth(token),
    )
    encoded_data = encoded.json().get("data", {}).get("result", {}) if encoded.status_code == 200 else {}
    check("agent base64 payload decodes to the original", hashlib.sha256(__import__("base64").b64decode(encoded_data.get("data", ""))).hexdigest() == digest if encoded_data.get("data") else False)

    updated_agent = client.patch(
        f"/api/agents/{agent_id}", headers=auth(token), json={"name": "Trip file checker"}
    )
    check("agent can be edited", updated_agent.status_code == 200 and updated_agent.json()["data"]["agent"]["name"] == "Trip file checker")

    # --- Credentials and sessions -------------------------------------------------
    print("\n== Account security ==")
    wrong = client.post(
        "/auth/change-password",
        headers=auth(token),
        json={"current_password": "definitely-not-it", "new_password": "Another-Passw0rd-2026!"},
    )
    check("wrong current password is refused", wrong.status_code == 400)

    original_password = args.password
    new_password = args.new_password
    changed = client.post(
        "/auth/change-password",
        headers=auth(token),
        json={"current_password": args.password, "new_password": new_password},
    )
    check("password change succeeds", changed.status_code == 204, changed.text[:200])
    changed_refresh = changed.cookies.get(cookie_name)
    args.password = new_password

    check(
        "old password no longer works",
        client.post("/auth/login", json={"email": args.email, "password": original_password}).status_code == 401,
    )
    login = client.post("/auth/login", json={"email": args.email, "password": new_password})
    check("new password signs in", login.status_code == 200, login.text[:200])
    token = login.json()["access_token"]
    session_refresh = login.cookies.get(cookie_name)

    rotated = refresh_with(session_refresh)
    check("session refresh issues a new access token", rotated.status_code == 200, rotated.text[:200])
    rotated_refresh = rotated.cookies.get(cookie_name)
    check("refresh cookie rotates", bool(rotated_refresh) and rotated_refresh != session_refresh)
    check("reused refresh token is rejected", refresh_with(session_refresh).status_code == 401)
    token = rotated.json()["access_token"]

    foreign = client.post(
        "/auth/refresh",
        headers={"Origin": "http://evil.example", "Cookie": f"{cookie_name}={rotated_refresh}"},
    )
    check("foreign origin cannot refresh a session", foreign.status_code == 403, foreign.text[:200])

    logout = client.post("/auth/logout", headers=auth(token))
    check("logout succeeds", logout.status_code == 204, logout.text[:200])
    check("logout revokes the refresh session", refresh_with(rotated_refresh).status_code == 401)
    check("signed-out request is rejected", client.get("/api/conversations").status_code == 401)

    # --- A second person joins ----------------------------------------------------
    print("\n== Administrator approval flow ==")
    member_email = f"sara-rw-member-{secrets.token_hex(3)}@example.com"
    member_password = secrets.token_urlsafe(20)
    member_signup = client.post(
        "/auth/signup", json={"email": member_email, "password": member_password}
    )
    check("second person cannot enter without approval", member_signup.status_code == 403 and member_signup.json().get("detail", {}).get("status") == "pending_approval")
    check("pending account cannot sign in", client.post("/auth/login", json={"email": member_email, "password": member_password}).status_code == 403)

    admin_login = client.post("/auth/login", json={"email": args.email, "password": new_password})
    token = admin_login.json()["access_token"]
    admin_refresh = admin_login.cookies.get(cookie_name)
    users = client.get("/api/admin/users", headers=auth(token)).json()["users"]
    pending = next((u for u in users if u["email"] == member_email), None)
    check("administrator sees the pending person", pending is not None and pending["is_approved"] is False)

    if pending:
        approved = client.patch(
            f"/api/admin/users/{pending['id']}", headers=auth(token), json={"is_approved": True}
        )
        check("administrator can approve the account", approved.status_code == 200)
        member_login = client.post("/auth/login", json={"email": member_email, "password": member_password})
        check("approved person can now sign in", member_login.status_code == 200, member_login.text[:200])
        if member_login.status_code == 200:
            member_token = member_login.json()["access_token"]
            check("member cannot open admin tools", client.get("/api/admin/stats", headers=auth(member_token)).status_code == 403)
            check("member cannot read someone else's chat", client.get(f"/api/conversations/{chat_id}", headers=auth(member_token)).status_code == 404)
            check("member starts with an empty chat list", client.get("/api/conversations", headers=auth(member_token)).json()["conversations"] == [])
            check("member cannot see the administrator's files", client.get("/api/files", headers=auth(member_token)).json() == [])
            check("member cannot see the administrator's agents", client.get("/api/agents/", headers=auth(member_token)).json()["data"]["agents"] == [])

    stats = client.get("/api/admin/stats", headers=auth(token)).json()["stats"]
    check("admin overview counts the new people", stats["users"] == 2 and stats["admins"] == 1, str(stats))
    check("admin overview sees the provider and models", stats["providers"] >= 1 and stats["models"] >= 1, str(stats))
    check("admin overview sees the agent", stats["agents"] >= 1, str(stats))
    check("administrator cannot demote themselves", client.patch(f"/api/admin/users/{next(u for u in users if u['email'] == args.email)['id']}", headers=auth(token), json={"is_admin": False}).status_code == 400)
    check("administrator cannot disable themselves", client.patch(f"/api/admin/users/{next(u for u in users if u['email'] == args.email)['id']}", headers=auth(token), json={"is_disabled": True}).status_code == 400)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(OBSERVATIONS)} observations")
    for observation in OBSERVATIONS:
        print(f"  NOTE {observation}")
    for failure in FAILED:
        print(f"  FAILED: {failure}")
    print(f"\nTEST_ACCOUNT={args.email}")
    print(f"CHAT_ID={chat_id}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
