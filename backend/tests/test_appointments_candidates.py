import asyncio
import json
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ttm import appointments, db, goals, memories, providers
from ttm.config import settings
from ttm.main import app

client = TestClient(app)
UTC = ZoneInfo("UTC")


@pytest.fixture(autouse=True)
def open_pairing(monkeypatch):
    monkeypatch.setattr(settings, "pairing", "open")


def ev(eid, title, start, end, **kw):
    return {"event_id": eid, "title": title, "start": start, "end": end, **kw}


def push(h, events, ws="2026-11-26T00:00:00Z", we="2026-11-27T00:00:00Z"):
    return client.put("/v1/ttm/calendar/events", headers=h, json={"window_start": ws, "window_end": we, "events": events}).json()


def conv(cid, start, end, text="We talked."):
    return {"id": cid, "language": "en", "discarded": False, "started_at": start, "finished_at": end,
            "structured": {"title": "t", "overview": "o"}, "transcript_segments": [{"id": "s", "start": 0, "end": 5, "text": text, "is_user": True}]}


DR = ev("e1", "Dr Mel Brooks", "2026-11-26T13:00:00Z", "2026-11-26T14:00:00Z", attendees=[{"name": "Dr Mel Brooks", "email": "mel@example.com"}], location="Clinic")


def test_conversation_during_the_appointment_is_linked(auth_header):
    h = auth_header()
    assert push(h, [DR, ev("e2", "Lunch", "2026-11-26T12:00:00Z", "2026-11-26T12:30:00Z")])["stored"] == 2
    during = conv("c1", "2026-11-26T13:10:00+00:00", "2026-11-26T13:40:00+00:00")
    assert appointments.link_conversation("alice", during) is True
    assert during["calendar_event"]["title"] == "Dr Mel Brooks" and during["calendar_event"]["attendees"] == ["Dr Mel Brooks"]


def test_arriving_early_counts_but_a_distant_conversation_does_not(auth_header):
    h = auth_header()
    push(h, [DR])
    early = conv("c1", "2026-11-26T12:56:00+00:00", "2026-11-26T13:20:00+00:00")
    assert appointments.link_conversation("alice", early)
    later = conv("c2", "2026-11-26T15:00:00+00:00", "2026-11-26T15:20:00+00:00")
    assert not appointments.link_conversation("alice", later)
    morning = conv("c3", "2026-11-26T09:00:00+00:00", "2026-11-26T09:30:00+00:00")
    assert not appointments.link_conversation("alice", morning)


def test_overlap_wins_all_day_and_declined_are_ignored_and_unlink_sticks(auth_header):
    h = auth_header()
    push(h, [DR, ev("b", "Conference week", "2026-11-26T00:00:00Z", "2026-11-26T23:59:00Z", all_day=True),
             ev("d", "Declined thing", "2026-11-26T13:00:00Z", "2026-11-26T14:00:00Z", status="declined"),
             ev("w", "Waiting room chat", "2026-11-26T13:00:00Z", "2026-11-26T13:20:00Z")])
    c = conv("c1", "2026-11-26T13:00:00+00:00", "2026-11-26T13:50:00+00:00")
    assert appointments.link_conversation("alice", c) and c["calendar_event"]["title"] == "Dr Mel Brooks"
    db.conv_put("alice", c)
    assert client.delete("/v1/conversations/c1/calendar-event", headers=h).status_code == 200
    again = db.conv_get("alice", "c1")
    assert again["calendar_event"] is None and appointments.link_conversation("alice", again) is False       # a manual unlink is respected
    assert client.post("/v1/conversations/c1/calendar-event/auto-link", headers=h).json()["title"] == "Dr Mel Brooks"   # asking again re-links


def test_events_arriving_late_link_existing_conversations_and_pushes_replace_the_window(auth_header):
    h = auth_header()
    db.conv_put("alice", conv("c1", "2026-11-26T13:05:00+00:00", "2026-11-26T13:30:00+00:00"))
    r = push(h, [DR])
    assert r["linked_conversations"] == 1 and db.conv_get("alice", "c1")["calendar_event"]["title"] == "Dr Mel Brooks"
    push(h, [])                                                  # the phone no longer reports it (deleted): it disappears
    assert client.get("/v1/calendar/google/events?time_min=2026-11-26T00:00:00Z&time_max=2026-11-27T00:00:00Z", headers=h).json() == []
    push(h, [DR], ws="2026-11-26T00:00:00Z", we="2026-11-27T00:00:00Z")
    push(h, [], ws="2026-11-28T00:00:00Z", we="2026-11-29T00:00:00Z")      # a different window leaves it alone
    got = client.get("/v1/calendar/google/events?time_min=2026-11-26T00:00:00Z&time_max=2026-11-27T00:00:00Z&q=brooks", headers=h).json()
    assert [e["title"] for e in got] == ["Dr Mel Brooks"] and got[0]["event_id"] == "e1" and "start_time" in got[0]


def test_manual_link_per_user_and_bad_input(auth_header):
    h = auth_header()
    push(h, [DR])
    db.conv_put("alice", conv("c1", "2026-11-20T10:00:00+00:00", "2026-11-20T10:10:00+00:00"))
    assert client.post("/v1/conversations/c1/calendar-event", headers=h, json={"event_id": "e1"}).json()["title"] == "Dr Mel Brooks"
    assert client.post("/v1/conversations/c1/calendar-event", headers=h, json={"event_id": "nope"}).status_code == 404
    assert client.get("/v1/calendar/google/events?time_min=2026-11-26T00:00:00Z&time_max=2026-11-27T00:00:00Z", headers=auth_header("bob")).json() == []
    assert client.put("/v1/ttm/calendar/events", headers=h, json={"events": []}).status_code == 400
    assert push(h, [{"title": "no id"}, {"event_id": "x", "start": "garbage", "end": "x"}])["stored"] == 0


def test_summary_and_memory_prompts_carry_the_appointment(auth_header, monkeypatch):
    prompts = []

    async def fake(prompt, max_tokens=None):
        prompts.append(prompt)
        return '{"title":"Visit","overview":"o","emoji":"x","category":"health","action_items":[],"memories":[]}'
    monkeypatch.setattr(providers, "complete", fake)
    db.kv_set("_server", "llm", {"provider": "openai", "base_url": "http://x/v1", "model": "m"})
    push(auth_header(), [DR])
    c = conv("c1", "2026-11-26T13:10:00+00:00", "2026-11-26T13:40:00+00:00")
    appointments.link_conversation("alice", c)
    from ttm import daily
    asyncio.run(daily.digest_conversation(c, "en", "alice"))
    assert 'Dr Mel Brooks' in prompts[0] and "calendar says" in prompts[0]
    asyncio.run(memories.extract(c, [], "en", "alice"))
    assert 'Dr Mel Brooks' in prompts[1]
    plain = conv("c2", "2026-11-26T18:00:00+00:00", "2026-11-26T18:10:00+00:00")
    asyncio.run(daily.digest_conversation(plain, "en", "alice"))
    assert "No calendar appointment" in prompts[2]


# ---- goal candidates ----
CAND = {"goal_candidates": [{"title": "Walk three times a week", "type": "numeric", "target": 3, "min": 0, "max": 3, "reasoning": "You said you need to walk more."},
                            {"title": "x", "type": "scale"}, "junk"], "memories": []}


def test_parse_candidates_is_defensive():
    assert memories.parse_candidates("nope") == [] and memories.parse_candidates('{"goal_candidates": 5}') == []
    got = memories.parse_candidates(json.dumps(CAND))
    assert len(got) == 1 and got[0]["suggested_title"] == "Walk three times a week" and got[0]["suggested_type"] == "numeric"


@pytest.fixture
def llm(monkeypatch):
    box = {"reply": "{}", "prompts": []}

    async def fake(prompt, max_tokens=None):
        box["prompts"].append(prompt)
        return box["reply"]
    monkeypatch.setattr(providers, "complete", fake)
    db.kv_set("_server", "llm", {"provider": "openai", "base_url": "http://x/v1", "model": "m"})
    return box


def test_conversations_offer_goals_but_never_create_them(auth_header, llm):
    h = auth_header()
    llm["reply"] = json.dumps(CAND)
    assert asyncio.run(memories.learn_from_conversation("alice", conv("c1", "2026-11-20T10:00:00+00:00", "2026-11-20T10:05:00+00:00"))) == 0
    assert client.get("/v1/goals/all", headers=h).json() == []                        # nothing was created
    cands = client.get("/v1/ttm/goal-candidates", headers=h).json()
    assert [c["suggested_title"] for c in cands] == ["Walk three times a week"] and cands[0]["conversation_id"] == "c1"
    # the same idea again, or something close, is not offered twice
    llm["reply"] = json.dumps({"goal_candidates": [{"title": "Walk 3 times per week", "type": "numeric", "target": 3, "reasoning": "again"}]})
    asyncio.run(memories.learn_from_conversation("alice", conv("c2", "2026-11-21T10:00:00+00:00", "2026-11-21T10:05:00+00:00")))
    assert len(client.get("/v1/ttm/goal-candidates", headers=h).json()) == 1
    assert "Walk three times a week" in llm["prompts"][1]                              # and the model is told what is already offered


def test_suggest_serves_a_candidate_first_then_accept_and_dismiss(auth_header, llm):
    h = auth_header()
    llm["reply"] = json.dumps(CAND)
    asyncio.run(memories.learn_from_conversation("alice", conv("c1", "2026-11-20T10:00:00+00:00", "2026-11-20T10:05:00+00:00")))
    n_prompts = len(llm["prompts"])
    s = client.get("/v1/goals/suggest", headers=h).json()
    assert s["suggested_title"] == "Walk three times a week" and s["reasoning"] == "You said you need to walk more." and len(llm["prompts"]) == n_prompts   # no model call
    cid = client.get("/v1/ttm/goal-candidates", headers=h).json()[0]["id"]               # offered once, still available to accept
    g = client.post(f"/v1/ttm/goal-candidates/{cid}/accept", headers=h).json()
    assert g["title"] == "Walk three times a week" and g["goal_type"] == "numeric" and g["source"] == "ttm_suggested"
    assert client.get("/v1/ttm/goal-candidates", headers=h).json() == [] and len(client.get("/v1/goals/all", headers=h).json()) == 1
    assert client.post(f"/v1/ttm/goal-candidates/{cid}/accept", headers=h).status_code == 404
    llm["reply"] = json.dumps({"goal_candidates": [{"title": "Call mom every Sunday", "type": "boolean", "reasoning": "r"}]})
    asyncio.run(memories.learn_from_conversation("alice", conv("c3", "2026-11-22T10:00:00+00:00", "2026-11-22T10:05:00+00:00")))
    cid2 = client.get("/v1/ttm/goal-candidates", headers=h).json()[0]["id"]
    assert client.post(f"/v1/ttm/goal-candidates/{cid2}/dismiss", headers=h).status_code == 200
    llm["reply"] = json.dumps({"goal_candidates": [{"title": "Call mom each Sunday", "type": "boolean", "reasoning": "r"}]})
    asyncio.run(memories.learn_from_conversation("alice", conv("c4", "2026-11-23T10:00:00+00:00", "2026-11-23T10:05:00+00:00")))
    assert client.get("/v1/ttm/goal-candidates", headers=h).json() == []                # a dismissed idea does not come back
