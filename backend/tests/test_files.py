"""File upload and access control."""

from __future__ import annotations

from urllib.parse import urlparse

from tests.conftest import auth


async def test_upload_list_download_delete(client, admin):
    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("notes.txt", b"hello sara", "text/plain")},
    )
    assert upload.status_code == 201, upload.text
    info = upload.json()
    assert info["filename"] == "notes.txt"
    assert info["file_size"] == len(b"hello sara")
    assert info["url"].startswith("/uploads/")

    listing = await client.get("/api/files", headers=auth(admin["token"]))
    assert listing.status_code == 200
    assert [row["file_id"] for row in listing.json()] == [info["file_id"]]

    # A download requires both a valid signed link and the owner's session.
    anonymous = await client.get(info["url"])
    assert anonymous.status_code == 401

    download = await client.get(info["url"], headers=auth(admin["token"]))
    assert download.status_code == 200
    assert download.content == b"hello sara"
    assert "attachment" in download.headers["content-disposition"]

    tampered = await client.get(
        info["url"].replace("token=", "token=x"), headers=auth(admin["token"])
    )
    assert tampered.status_code == 403

    deleted = await client.delete(
        f"/api/files/{info['file_id']}", headers=auth(admin["token"])
    )
    assert deleted.status_code == 204
    listing = await client.get("/api/files", headers=auth(admin["token"]))
    assert listing.json() == []


async def test_uploads_are_private_between_users(client, admin, member):
    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("secret.txt", b"admin only", "text/plain")},
    )
    info = upload.json()

    listing = await client.get("/api/files", headers=auth(member["token"]))
    assert listing.json() == []

    denied = await client.delete(
        f"/api/files/{info['file_id']}", headers=auth(member["token"])
    )
    assert denied.status_code == 404

    # Even with the exact signed URL, another user cannot download the file.
    stolen = await client.get(info["url"], headers=auth(member["token"]))
    assert stolen.status_code == 404

    # The admin does not list another member's file either.
    member_upload = await client.post(
        "/api/files/upload",
        headers=auth(member["token"]),
        files={"file": ("member.txt", b"member data", "text/plain")},
    )
    assert member_upload.status_code == 201
    admin_listing = await client.get("/api/files", headers=auth(admin["token"]))
    assert all(row["filename"] != "member.txt" for row in admin_listing.json())


async def test_safe_filename_and_size_limit(client, admin, monkeypatch):
    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("../../evil name?.txt", b"data", "text/plain")},
    )
    assert upload.status_code == 201
    assert "/" not in upload.json()["filename"]
    assert ".." not in upload.json()["filename"]

    from core.config import settings

    monkeypatch.setattr(settings, "max_upload_size_mb", 1)
    too_big = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("big.bin", b"x" * (1024 * 1024 + 10), "application/octet-stream")},
    )
    assert too_big.status_code == 413
