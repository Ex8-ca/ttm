import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from ttm import db, goals, memories, providers
from ttm.config import settings
from ttm.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def open_pairing(monkeypatch):
    monkeypatch.setattr(settings, "pairing", "open")        # these tests use several uids to check per-user isolation


def conv(cid="c1", overview="Talked about the boat."):
    return {"id": cid, "language": "en", "discarded": False, "started_at": "2026-11-20T10:00:00+00:00", "finished_at": "2026-11-20T10:05:00+00:00",
            "structured": {"title": "Boat", "overview": overview},
            "transcript_segments": [{"id": "s1", "start": 0, "end": 3, "text": "I keep my boat at Lake Diefenbaker.", "is_user": True},
                                    {"id": "s2", "start": 4, "end": 7, "text": "Deanna prefers mocktails.", "is_user": True}]}


@pytest.fixture
def llm(monkeypatch):
    """Replace the model with a canned reply and record the prompts it was sent."""
    box = {"reply": "{}", "prompts": []}

    async def fake(prompt, max_tokens=None):
        box["prompts"].append(prompt)
        if isinstance(box["reply"], Exception):
            raise box["reply"]
        return box["reply"]
    monkeypatch.setattr(providers, "complete", fake)
    db.kv_set("_server", "llm", {"provider": "openai", "base_url": "http://x/v1", "model": "m"})
    return box


def test_parse_extraction_is_defensive():
    assert memories.parse_extraction("not json") == []
    assert memories.parse_extraction('{"memories": "nope"}') == []
    good = memories.parse_extraction('```json\n{"memories":[{"content":"The user keeps a boat at Lake Diefenbaker.","category":"system"},'
                                     '"short", {"content":"x"}, 5, {"content":"Deanna prefers mocktails in summer","category":"weird"}]}\n```')
    assert [m["category"] for m in good] == ["system", "interesting"]
    assert len(memories.parse_extraction(json.dumps({"memories": [{"content": f"fact number {i} is here"} for i in range(20)]}))) == memories.MAX_PER_CONV


def test_duplicates_are_caught_but_new_details_are_not():
    known = ["The user keeps a boat at Lake Diefenbaker."]
    assert memories.is_duplicate("User keeps their boat at Lake Diefenbaker", known)
    assert not memories.is_duplicate("The user's boat is a 21 foot Bayliner", known)


def test_learning_stores_dedupes_and_marks_conversation(llm):
    llm["reply"] = json.dumps({"memories": [{"content": "The user keeps a boat at Lake Diefenbaker.", "category": "system"},
                                            {"content": "Deanna prefers mocktails.", "category": "system"}]})
    assert asyncio.run(memories.learn_from_conversation("alice", conv())) == 2
    assert "Lake Diefenbaker" in llm["prompts"][0] and "(nothing yet)" in llm["prompts"][0]
    assert asyncio.run(memories.learn_from_conversation("alice", conv())) == 0          # same conversation is never mined twice
    assert len(llm["prompts"]) == 1
    assert asyncio.run(memories.learn_from_conversation("alice", conv("c2"))) == 0      # same facts again -> dropped as duplicates
    assert "Lake Diefenbaker" in llm["prompts"][1]                                      # ...because the model is told what is already known
    assert len(db.mem_list("alice")) == 2


def test_a_conversation_with_nothing_to_keep_is_not_mined_twice(llm):
    llm["reply"] = '{"memories": []}'
    db.conv_put("alice", conv("quiet"))
    assert asyncio.run(memories.learn_from_conversation("alice", db.conv_get("alice", "quiet"))) == 0
    assert db.conv_get("alice", "quiet")["memories_mined"] is True
    assert asyncio.run(memories.learn_from_conversation("alice", db.conv_get("alice", "quiet"))) == 0
    assert len(llm["prompts"]) == 1


def test_a_model_failure_is_retried_later(llm):
    db.conv_put("alice", conv("flaky"))
    llm["reply"] = RuntimeError("down")
    asyncio.run(memories.learn_from_conversation("alice", db.conv_get("alice", "flaky")))
    assert not db.conv_get("alice", "flaky").get("memories_mined")


def test_learning_never_raises_and_skips_without_a_model(llm):
    llm["reply"] = RuntimeError("model down")
    assert asyncio.run(memories.learn_from_conversation("alice", conv())) == 0
    assert db.mem_list("alice") == []
    db.kv_set("_server", "llm", {"provider": "none"})
    assert asyncio.run(memories.learn_from_conversation("alice", conv("c9"))) == 0


def test_memory_http_roundtrip(auth_header):
    h = auth_header()
    assert client.get("/v3/memories", headers=h).json() == []
    m = client.post("/v3/memories", headers=h, json={"content": "I like margaritas", "visibility": "private", "category": "manual"}).json()
    assert m["content"] == "I like margaritas" and m["manually_added"] and m["uid"] == "alice" and "layer" in m and m["created_at"]
    assert client.get("/v3/memories", headers=auth_header("bob")).json() == []              # per-user
    r = client.patch(f"/v3/memories/{m['id']}", headers=h, json={"value": "I love margaritas"}).json()
    assert r["status"] == "ok" and r["memory"]["content"] == "I love margaritas" and r["memory"]["edited"]
    assert client.patch(f"/v3/memories/{m['id']}/visibility?value=public", headers=h).status_code == 200
    assert client.patch(f"/v3/memories/{m['id']}/baseline?value=true", headers=h).status_code == 200
    assert client.post(f"/v3/memories/{m['id']}/review?value=false", headers=h).status_code == 200
    got = client.get("/v3/memories", headers=h).json()[0]
    assert got["visibility"] == "public" and got["is_baseline"] and got["is_dismissed"]
    assert client.delete(f"/v3/memories/{m['id']}", headers=h).status_code == 200
    assert client.delete(f"/v3/memories/{m['id']}", headers=h).status_code == 404
    assert client.post("/v3/memories", headers=h, json={"content": "  "}).status_code == 400


def test_delete_all_memories_only_touches_the_caller(auth_header):
    for u in ("alice", "bob"):
        client.post("/v3/memories", headers=auth_header(u), json={"content": f"fact of {u}"})
    client.delete("/v3/memories", headers=auth_header("alice"))
    assert client.get("/v3/memories", headers=auth_header("alice")).json() == []
    assert len(client.get("/v3/memories", headers=auth_header("bob")).json()) == 1


def test_goal_crud_progress_and_wire_shape(auth_header):
    h = auth_header()
    assert client.get("/v1/goals", headers=h).json() is None and client.get("/v1/goals/all", headers=h).json() == []
    g = client.post("/v1/goals", headers=h, json={"title": "Walk 3 times a week", "goal_type": "numeric", "target_value": 3, "current_value": 0, "min_value": 0, "max_value": 3, "unit": "walks"}).json()
    for k in ("id", "goal_id", "title", "desired_outcome", "goal_type", "target_value", "current_value", "min_value", "max_value", "is_active", "status", "source", "created_at", "updated_at"):
        assert k in g
    assert g["status"] in ("background", "focused", "paused", "achieved", "abandoned") and g["unit"] == "walks"
    assert client.get("/v1/goals", headers=h).json()["id"] == g["id"]
    assert client.patch(f"/v1/goals/{g['id']}/progress?current_value=2", headers=h).json()["current_value"] == 2
    u = client.patch(f"/v1/goals/{g['id']}", headers=h, json={"title": "Walk 4 times", "target_value": 4}).json()
    assert u["title"] == "Walk 4 times" and u["target_value"] == 4 and u["max_value"] >= 4
    assert [x["value"] for x in client.get(f"/v1/goals/{g['id']}/history", headers=h).json()] == [2, 0]
    assert client.get("/v1/goals/all", headers=auth_header("bob")).json() == []
    assert client.delete(f"/v1/goals/{g['id']}", headers=h).json() == {"success": True, "deleted_id": g["id"]}
    assert client.get("/v1/goals", headers=h).json() is None


def test_canonical_goal_is_idempotent(auth_header):
    h = {**auth_header(), "Idempotency-Key": "k1"}
    a = client.post("/v1/goals/canonical", headers=h, json={"title": "Remember more", "desired_outcome": "Remember more", "source": "user"}).json()
    b = client.post("/v1/goals/canonical", headers=h, json={"title": "Remember more", "desired_outcome": "Remember more", "source": "user"}).json()
    assert a["id"] == b["id"] and len(client.get("/v1/goals/all", headers=auth_header()).json()) == 1


def test_goal_suggest_uses_evidence_and_cleans_output(auth_header, llm):
    db.conv_put("alice", conv())
    db.mem_put("alice", memories.make_memory("alice", "The user wants to lose weight before spring."))
    llm["reply"] = '{"suggested_title":"Walk 30 min daily","suggested_type":"numeric","suggested_target":5,"suggested_min":0,"suggested_max":3,"reasoning":"You mentioned weight."}'
    r = client.get("/v1/goals/suggest", headers=auth_header()).json()
    assert r["suggested_title"] == "Walk 30 min daily" and r["suggested_max"] >= r["suggested_target"] == 5
    assert "lose weight" in llm["prompts"][0] and "Boat" in llm["prompts"][0]
    llm["reply"] = "garbage"
    assert client.get("/v1/goals/suggest", headers=auth_header()).status_code == 503


def test_goal_advice(auth_header, llm):
    h = auth_header()
    assert "Set a goal first" in client.get("/v1/goals/advice", headers=h).json()["advice"]
    client.post("/v1/goals", headers=h, json={"title": "Read more", "goal_type": "numeric", "target_value": 5, "min_value": 0, "max_value": 5})
    llm["reply"] = "You are at 0 of 5.\nRead ten pages tonight."
    assert client.get("/v1/goals/advice", headers=h).json()["advice"] == "You are at 0 of 5. Read ten pages tonight."
    llm["reply"] = RuntimeError("down")
    assert client.get("/v1/goals/advice", headers=h).status_code == 503


def test_clean_suggestion_bounds():
    s = goals.clean_suggestion({"suggested_title": "x", "suggested_type": "boolean", "suggested_target": 9})
    assert (s["suggested_min"], s["suggested_max"], s["suggested_target"]) == (0, 1, 1)
    assert goals.clean_suggestion({"suggested_type": "bogus"})["suggested_type"] == "scale"
