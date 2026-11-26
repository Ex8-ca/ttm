import asyncio

import pytest
from fastapi.testclient import TestClient

from ttm import daily, db, providers, tasks
from ttm.config import settings
from ttm.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def open_pairing(monkeypatch):
    monkeypatch.setattr(settings, "pairing", "open")


def conv(cid="c1", items=None, start="2026-11-20T10:00:00+00:00"):
    return {"id": cid, "language": "en", "discarded": False, "started_at": start, "finished_at": "2026-11-20T10:05:00+00:00", "created_at": start,
            "structured": {"title": "t", "overview": "o", "action_items": items if items is not None else []},
            "transcript_segments": [{"id": "s", "start": 0, "end": 5, "text": "We talked.", "is_user": True}]}


def test_parse_due():
    assert tasks.parse_due("2026-11-28").startswith("2026-11-28T12:00")
    assert tasks.parse_due("2026-11-28T09:30:00-06:00") == "2026-11-28T15:30:00+00:00"
    assert tasks.parse_due("tomorrow") is None and tasks.parse_due(None) is None and tasks.parse_due("") is None and tasks.parse_due(5) is None


def test_conversation_items_become_tasks_once_and_duplicates_are_skipped():
    c = conv(items=[{"description": "Call the dentist to rebook", "due": "2026-11-28"}, {"description": "Call the dentist to rebook"},
                    {"description": "ok"}, {"description": "Order two tubes and masks", "completed": False, "due": "tomorrow"}])
    assert tasks.sync_conversation("alice", c) == 2 and c["tasks_synced"] is True
    got = {t["description"]: t for t in db.task_list("alice")}
    assert got["Call the dentist to rebook"]["due_at"].startswith("2026-11-28") and got["Order two tubes and masks"]["due_at"] is None
    assert got["Order two tubes and masks"]["conversation_id"] == "c1"
    assert tasks.sync_conversation("alice", c) == 0                                    # a conversation is synced once
    again = conv("c2", items=[{"description": "Call the dentist to rebook!"}])
    assert tasks.sync_conversation("alice", again) == 0                                # the same task from another talk is not duplicated


def test_a_deleted_task_does_not_come_back(auth_header):
    h = auth_header()
    c = conv(items=[{"description": "Hem the hoodie for Shannon"}])
    db.conv_put("alice", c)
    assert tasks.import_existing("alice") == {"conversations": 1, "added": 1}
    tid = client.get("/v1/action-items", headers=h).json()["action_items"][0]["id"]
    assert client.delete(f"/v1/action-items/{tid}", headers=h).status_code == 204
    assert tasks.import_existing("alice") == {"conversations": 0, "added": 0}
    assert client.get("/v1/action-items", headers=h).json() == {"action_items": [], "has_more": False}


def test_http_crud_filters_paging_and_isolation(auth_header):
    h = auth_header()
    a = client.post("/v1/action-items", headers=h, json={"description": "Buy steaks", "due_at": "2026-11-27T18:00:00Z"}).json()
    b = client.post("/v1/action-items", headers=h, json={"description": "Pay the invoice", "completed": True}).json()
    for k in ("id", "description", "completed", "created_at", "updated_at", "due_at", "sort_order", "indent_level"):
        assert k in a
    assert client.post("/v1/action-items", headers=h, json={"description": " "}).status_code == 400
    assert len(client.get("/v1/action-items", headers=h).json()["action_items"]) == 2
    assert [t["id"] for t in client.get("/v1/action-items?completed=false", headers=h).json()["action_items"]] == [a["id"]]
    assert [t["id"] for t in client.get("/v1/action-items?completed=true", headers=h).json()["action_items"]] == [b["id"]]
    page = client.get("/v1/action-items?limit=1", headers=h).json()
    assert len(page["action_items"]) == 1 and page["has_more"] is True
    assert client.get("/v1/action-items?limit=1&offset=1", headers=h).json()["has_more"] is False
    assert len(client.get("/v1/action-items?due_start_date=2026-11-27T00:00:00Z&due_end_date=2026-11-28T00:00:00Z", headers=h).json()["action_items"]) == 1
    p = client.patch(f"/v1/action-items/{a['id']}", headers=h, json={"completed": True, "description": "Buy two steaks"}).json()
    assert p["completed"] and p["completed_at"] and p["description"] == "Buy two steaks"
    p = client.patch(f"/v1/action-items/{a['id']}", headers=h, json={"completed": False, "due_at": None}).json()
    assert not p["completed"] and p["completed_at"] is None and p["due_at"] is None
    assert client.get(f"/v1/action-items/{a['id']}", headers=h).json()["id"] == a["id"]
    assert client.get("/v1/action-items", headers=auth_header("bob")).json()["action_items"] == []
    assert client.patch(f"/v1/action-items/{a['id']}", headers=auth_header("bob"), json={"completed": True}).status_code == 404
    r = client.post("/v1/action-items/batch-delete", headers=h, json={"ids": [a["id"], "nope"]}).json()
    assert r == {"status": "ok", "deleted_count": 1, "deleted_ids": [a["id"]]}
    r = client.patch("/v1/action-items/batch", headers=h, json={"items": [{"id": b["id"], "sort_order": 3, "indent_level": 1}, {"id": "nope", "sort_order": 1}]}).json()
    assert r == {"status": "ok", "updated_count": 1, "updated_ids": [b["id"]]}
    assert client.get(f"/v1/action-items/{b['id']}", headers=h).json()["sort_order"] == 3


def test_summary_creates_tasks_with_dates_resolved_from_the_conversation_day(monkeypatch):
    seen = []

    async def fake(prompt, max_tokens=None):
        seen.append(prompt)
        return ('{"title":"Plans","overview":"o","emoji":"x","category":"personal",'
                '"action_items":[{"description":"Pick up the steaks","due":"2026-11-21"}]}')
    monkeypatch.setattr(providers, "complete", fake)
    db.kv_set("_server", "llm", {"provider": "openai", "base_url": "http://x/v1", "model": "m"})
    c = conv(items=[])
    assert asyncio.run(daily.digest_conversation(c, "en", "alice")) is True
    assert "Today is 2026-11-20 (Friday)" in seen[0]
    t = db.task_list("alice")
    assert [x["description"] for x in t] == ["Pick up the steaks"] and t[0]["due_at"].startswith("2026-11-21") and c["tasks_synced"]


def test_tv_in_the_background_makes_no_tasks_when_speakers_are_recognised(monkeypatch):
    monkeypatch.setattr(settings, "speakers_enabled", True)
    seg = lambda mine: {"id": "x", "start": 0, "end": 1, "text": "hi", "is_user": mine}
    tv = conv("tv", items=[{"description": "Conduct hostage negotiation with Jeremy"}])
    tv["transcript_segments"] = [seg(False)] * 60 + [seg(True)] * 2
    assert tasks.sync_conversation("alice", tv) == 0 and tv["tasks_synced"] is True
    mine = conv("mine", items=[{"description": "Pick up the steaks tonight"}])
    mine["transcript_segments"] = [seg(True)] * 6 + [seg(False)] * 4
    assert tasks.sync_conversation("alice", mine) == 1
    quiet = conv("quiet", items=[{"description": "Call the bank about the card"}])
    quiet["transcript_segments"] = [seg(True)] * 12 + [seg(False)] * 120          # long talk with company: 12 of 132, but 10+ of them are the owner's
    assert tasks.sync_conversation("alice", quiet) == 1
