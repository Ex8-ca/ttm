from datetime import date, datetime
from zoneinfo import ZoneInfo

from ttm import chat, db

UTC = ZoneInfo("UTC")


def test_terms_drop_stopwords_and_short_words():
    assert chat._terms("What did Deanna say about the generator?") == ["deanna", "generator"]
    assert chat._terms("is it ok") == []


def window_days(q):
    w = chat._window(q, UTC)
    return None if w is None else (w[0], w[1])


def test_window_phrases():
    today = datetime.now(UTC).date()
    assert window_days("what happened today")[0] == today
    assert (today - window_days("anything yesterday")[0]).days == 1
    ws, we = window_days("what did I do last week")
    assert (we - ws).days == 7 and ws.weekday() == 0 and we <= today
    ws, we = window_days("summary of this week")
    assert ws.weekday() == 0 and we > today - __import__("datetime").timedelta(days=1)
    assert window_days("tell me about the boat") is None


def put(cid, title, text, started):
    db.conv_put("u", {"id": cid, "started_at": started, "finished_at": started, "discarded": False,
                      "structured": {"title": title, "overview": ""}, "transcript_segments": [{"id": cid + "s", "text": text}]})


def test_retrieve_ranks_keyword_hits_and_title_outweighs_body():
    put("a", "Boat engine", "we talked", "2026-01-01T10:00:00+00:00")
    put("b", "Lunch", "the engine engine", "2026-01-02T10:00:00+00:00")
    put("c", "Garden", "tomatoes", "2026-01-03T10:00:00+00:00")
    ids = [c["id"] for c in chat.retrieve("u", "engine problems")]
    assert ids[:2] == ["a", "b"] and "c" not in ids


def test_retrieve_falls_back_to_most_recent_when_nothing_matches():
    for i in range(6):
        put(f"c{i}", "x", "nothing", f"2026-01-0{i + 1}T10:00:00+00:00")
    assert [c["id"] for c in chat.retrieve("u", "zebra")] == ["c5", "c4", "c3", "c2"]


def test_retrieve_scoped_to_one_conversation_and_to_one_user():
    put("a", "A", "text", "2026-01-01T10:00:00+00:00")
    assert [c["id"] for c in chat.retrieve("u", "anything", only_conv="a")] == ["a"]
    assert chat.retrieve("other", "anything", only_conv="a") == []
