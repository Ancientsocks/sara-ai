"""Agents."""

from __future__ import annotations

from tests.conftest import auth


async def test_agent_types_and_crud(client, admin):
    types = await client.get("/api/agents/types", headers=auth(admin["token"]))
    assert types.status_code == 200
    assert "file" in types.json()["data"]["types"]

    created = await client.post(
        "/api/agents/?agent_type=file&name=Inspector&description=Checks%20files",
        headers=auth(admin["token"]),
    )
    assert created.status_code == 201, created.text
    agent = created.json()["data"]["agent"]
    assert agent["name"] == "Inspector"
    assert "get_file_info" in agent["capabilities"]

    listing = await client.get("/api/agents/", headers=auth(admin["token"]))
    assert [row["agent_id"] for row in listing.json()["data"]["agents"]] == [agent["agent_id"]]

    patched = await client.patch(
        f"/api/agents/{agent['agent_id']}",
        headers=auth(admin["token"]),
        json={"description": "Updated", "system_prompt": "Be precise."},
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["agent"]["description"] == "Updated"

    removed = await client.delete(
        f"/api/agents/{agent['agent_id']}", headers=auth(admin["token"])
    )
    assert removed.status_code == 204
    listing = await client.get("/api/agents/", headers=auth(admin["token"]))
    assert listing.json()["data"]["agents"] == []


async def test_file_agent_execution(client, admin):
    created = await client.post(
        "/api/agents/?agent_type=file&name=File%20agent", headers=auth(admin["token"])
    )
    agent_id = created.json()["data"]["agent"]["agent_id"]

    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("report.txt", b"quarterly numbers", "text/plain")},
    )
    filename = upload.json()["filename"]

    executed = await client.post(
        f"/api/agents/{agent_id}/execute?task=Inspect",
        headers=auth(admin["token"]),
        json={"task_type": "get_file_info", "filename": filename},
    )
    assert executed.status_code == 200, executed.text
    result = executed.json()["data"]["result"]
    assert result["filename"] == filename
    assert result["file_size"] == len(b"quarterly numbers")

    listed = await client.post(
        f"/api/agents/{agent_id}/execute?task=List",
        headers=auth(admin["token"]),
        json={"task_type": "list_files"},
    )
    assert listed.status_code == 200
    assert listed.json()["data"]["result"]["file_count"] == 1

    invalid = await client.post(
        f"/api/agents/{agent_id}/execute?task=Bad",
        headers=auth(admin["token"]),
        json={"task_type": "rm_rf"},
    )
    assert invalid.status_code == 400


async def test_agents_are_private(client, admin, member):
    created = await client.post(
        "/api/agents/?agent_type=file&name=Admin%20agent", headers=auth(admin["token"])
    )
    agent_id = created.json()["data"]["agent"]["agent_id"]
    listing = await client.get("/api/agents/", headers=auth(member["token"]))
    assert listing.json()["data"]["agents"] == []
    executed = await client.post(
        f"/api/agents/{agent_id}/execute?task=x",
        headers=auth(member["token"]),
        json={"task_type": "list_files"},
    )
    assert executed.status_code == 404
