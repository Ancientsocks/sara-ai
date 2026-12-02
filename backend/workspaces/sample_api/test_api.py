from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_create_and_list():
    r = client.post("/tasks", params={"title": "demo"})
    assert r.status_code == 200
    assert r.json()["title"] == "demo"
    r2 = client.get("/tasks")
    assert len(r2.json()) == 1
