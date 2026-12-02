"""Verify chats, files, and agents survive a database/backend restart.

    python scripts/post_restart_check.py --email you@example.com --password '...' \
        --conversation "My chat" --filename report.csv --agent "My agent"
"""

import argparse
import hashlib
import sys
import time

import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--base-url", default="http://127.0.0.1")
parser.add_argument("--email", required=True)
parser.add_argument("--password", required=True)
parser.add_argument("--conversation", required=True)
parser.add_argument("--filename", required=True)
parser.add_argument("--agent", required=True)
args = parser.parse_args()
base = args.base_url.rstrip("/")

with httpx.Client(base_url=base, timeout=httpx.Timeout(120, connect=10)) as client:
    for _ in range(30):
        try:
            if client.get("/readyz").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)

    login = client.post("/auth/login", json={"email": args.email, "password": args.password})
    print("login_after_restart=", login.status_code)
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    conversations = client.get("/api/conversations", headers=headers).json()["conversations"]
    chat = next((c for c in conversations if c["title"] == args.conversation), None)
    detail = (
        client.get(f"/api/conversations/{chat['id']}", headers=headers).json()["conversation"]
        if chat
        else {}
    )
    messages = detail.get("messages", [])
    print("conversation_found=", bool(chat))
    print("conversation_messages=", len(messages))
    print("conversation_roles=", [m["role"] for m in messages])

    files = client.get("/api/files", headers=headers).json()
    upload = next((f for f in files if f["filename"] == args.filename), None)
    print("file_listed=", bool(upload))
    download_ok = False
    download = None
    if upload:
        download = client.get(upload["url"])
        download_ok = download.status_code == 200 and len(download.content) == upload["file_size"]
        print("file_download_status=", download.status_code)
        print("file_size_matches=", download_ok)

    agents = client.get("/api/agents/", headers=headers).json()["data"]["agents"]
    agent = next((a for a in agents if a["name"] == args.agent), None)
    print("agent_found=", bool(agent))
    agent_ok = False
    if agent:
        run = client.post(
            f"/api/agents/{agent['agent_id']}/execute",
            params={"task": "List files after restart"},
            json={"task_type": "list_files"},
            headers=headers,
        )
        result = run.json().get("data", {}).get("result", {})
        agent_ok = run.status_code == 200 and result.get("file_count", 0) >= 1
        print("agent_runs_after_restart=", agent_ok)

    ok = bool(chat) and len(messages) > 0 and bool(upload) and download_ok and bool(agent) and agent_ok
    print("RESULT=" + ("PASS" if ok else "FAIL"))
    sys.exit(0 if ok else 1)
