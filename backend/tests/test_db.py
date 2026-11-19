import pytest

from ttm import db


def conv(cid, started="2026-01-01T10:00:00+00:00", discarded=False, segs=()):
    return {"id": cid, "started_at": started, "finished_at": started, "discarded": discarded,
            "transcript_segments": [{"id": s, "text": "hi"} for s in segs]}


def test_roundtrip_and_newest_first():
    db.conv_put("u", conv("a", "2026-01-01T10:00:00+00:00"))
    db.conv_put("u", conv("b", "2026-01-02T10:00:00+00:00"))
    assert [c["id"] for c in db.conv_list("u")] == ["b", "a"]
    assert db.conv_get("u", "a")["id"] == "a"


def test_discarded_hidden_unless_asked():
    db.conv_put("u", conv("a", discarded=True))
    assert db.conv_list("u") == []
    assert len(db.conv_list("u", include_discarded=True)) == 1


def test_users_cannot_see_or_delete_each_others_conversations():
    db.conv_put("alice", conv("a"))
    assert db.conv_get("bob", "a") is None
    assert db.conv_list("bob") == []
    assert db.conv_delete("bob", "a") is False
    assert db.conv_get("alice", "a") is not None


def test_delete_removes_conversation_and_its_voice_embeddings():
    db.conv_put("u", conv("a", segs=("s1", "s2")))
    db.emb_put_many("u", {"s1": [0.1, 0.2], "s2": [0.3, 0.4], "other": [1.0, 1.0]})
    assert db.conv_delete("u", "a") is True
    assert set(db.emb_get("u", ["s1", "s2", "other"])) == {"other"}


def test_kv_roundtrip_and_default():
    assert db.kv_get("u", "x", "dflt") == "dflt"
    db.kv_set("u", "x", {"a": 1})
    db.kv_set("u", "x", {"a": 2})
    assert db.kv_get("u", "x") == {"a": 2}


def test_failed_transaction_rolls_back():
    with pytest.raises(RuntimeError):
        with db.tx() as c:
            c.execute("INSERT INTO kv(uid,k,v) VALUES('u','k','1')")
            raise RuntimeError("boom")
    assert db.kv_get("u", "k") is None


def test_pagination():
    for i in range(5):
        db.conv_put("u", conv(f"c{i}", f"2026-01-0{i + 1}T00:00:00+00:00"))
    assert [c["id"] for c in db.conv_list("u", limit=2, offset=1)] == ["c3", "c2"]
