"""Daily recap. Runs once a day at the user's chosen local hour (default 23:00): digests each of the day's conversations with the
configured LLM (filling in title / overview / action items), then writes the whole-day recap the app's Daily Recaps screen reads.
Nothing is sent to an LLM while a conversation is being recorded."""
import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db, providers
from .config import settings

log = logging.getLogger("ttm.daily")


def user_tz(uid) -> ZoneInfo:
    name = db.kv_get(uid, "time_zone", None) or settings.timezone
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def day_bounds(uid, date_str):
    tz = user_tz(uid)
    d = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)
    return d.astimezone(timezone.utc).isoformat(), (d + timedelta(days=1)).astimezone(timezone.utc).isoformat()


def local_hhmm(iso_s, tz):
    return datetime.fromisoformat(iso_s).astimezone(tz).strftime("%H:%M")


def transcript_of(conv, cap) -> str:
    lines = []
    for s in conv["transcript_segments"]:
        who = s.get("person_id") or ("You" if s.get("is_user") else "Speaker")
        m, sec = divmod(int(s["start"]), 60)
        lines.append(f"[{m:02d}:{sec:02d}] {who}: {s['text']}")
    t = "\n".join(lines)
    return t if len(t) <= cap else t[: cap // 2] + "\n[... middle omitted ...]\n" + t[-cap // 2:]


def minutes(conv) -> int:
    segs = conv.get("transcript_segments") or []
    return int(round((segs[-1]["end"] if segs else 0) / 60))


async def digest_conversation(conv, language) -> bool:
    """Fill title/overview/emoji/category/action_items via the LLM. Returns True if the LLM produced it."""
    if conv.get("llm_summarized"):
        return True
    out = await providers.summarize(transcript_of(conv, settings.llm_max_chars), language)
    if not out.get("llm"):
        return False
    st = conv["structured"]
    st.update({"title": str(out["title"])[:120], "overview": str(out["overview"]), "emoji": str(out["emoji"]), "category": str(out["category"]),
               "action_items": [{"description": str(a.get("description", "")), "completed": False}
                                for a in out["action_items"] if isinstance(a, dict) and a.get("description")]})
    conv["llm_summarized"] = True
    return True


async def build(uid, date_str, language="en"):
    start, end = day_bounds(uid, date_str)
    convs = db.conv_between(uid, start, end)
    if not convs:
        return None
    tz = user_tz(uid)
    ids, digest_lines, n_sum = {}, [], 0
    for i, c in enumerate(convs, 1):
        cid = f"c{i}"
        ids[cid] = c["id"]
        if await digest_conversation(c, language):
            n_sum += 1
            db.conv_put(uid, c)
        st = c["structured"]
        acts = "; ".join(a["description"] for a in st.get("action_items", []))
        digest_lines.append(f"[{cid}] {local_hhmm(c['started_at'], tz)} {st.get('emoji','')} {st.get('title','')} - {st.get('overview','')[:400]}"
                            + (f" Tasks: {acts}" if acts else ""))
    llm = {}
    try:
        prompt = providers.load_template("daily.md").replace("{{date}}", date_str).replace("{{language}}", language) \
            .replace("{{digests}}", "\n".join(digest_lines)[: settings.llm_max_chars * 2])
        llm = providers._extract_json(await providers.complete(prompt, max_tokens=1800))
    except Exception as e:
        log.warning("daily synthesis failed: %s", e)

    def src(x):
        return ids.get(str(x), "")
    acts_all = [{"description": a["description"], "completed": False, "priority": "medium", "source_conversation_id": c["id"]}
                for c in convs for a in c["structured"].get("action_items", [])]
    if isinstance(llm.get("action_items"), list) and llm["action_items"]:
        acts_all = [{"description": str(a.get("description", "")), "completed": False,
                     "priority": a.get("priority") if a.get("priority") in ("high", "medium", "low") else "medium",
                     "source_conversation_id": src(a.get("source"))} for a in llm["action_items"] if isinstance(a, dict) and a.get("description")]
    summ = {
        "id": str(uuid.uuid4()), "date": date_str, "created_at": datetime.now(timezone.utc).isoformat(),
        "headline": str(llm.get("headline") or f"{len(convs)} conversation(s)")[:120],
        "overview": str(llm.get("overview") or "\n".join(l[:200] for l in digest_lines)),
        "day_emoji": str(llm.get("day_emoji") or "🗓️"),
        "stats": {"total_conversations": len(convs), "summarized_conversations": n_sum, "total_duration_minutes": sum(minutes(c) for c in convs),
                  "action_items_count": len(acts_all), "action_items_created": len(acts_all)},
        "highlights": [{"topic": str(h.get("topic", "")), "emoji": str(h.get("emoji", "")), "summary": str(h.get("summary", "")),
                        "conversation_ids": [src(x) for x in h.get("conversation_ids", []) if src(x)]}
                       for h in (llm.get("highlights") or [])[:5] if isinstance(h, dict) and h.get("topic")],
        "action_items": acts_all,
        "decisions_made": [{"decision": str(d.get("decision", "")), "conversation_id": src(d.get("source"))}
                           for d in (llm.get("decisions_made") or [])[:3] if isinstance(d, dict) and d.get("decision")],
        "unresolved_questions": [{"question": str(q.get("question", "")), "conversation_id": src(q.get("source"))}
                                 for q in (llm.get("unresolved_questions") or [])[:3] if isinstance(q, dict) and q.get("question")],
        "knowledge_nuggets": [], "locations": [], "memories_learned": [],
    }
    db.daily_put(uid, date_str, summ)
    log.info("daily recap %s for %s: %d conversations (%d digested by LLM)", date_str, uid[:8], len(convs), n_sum)
    return summ


async def scheduler():
    """Every minute: for each user whose local clock has reached their recap hour and who has no recap for today yet, build it."""
    await asyncio.sleep(5)
    while True:
        try:
            for uid in db.uids():
                st = db.kv_get(uid, "daily_settings", {"enabled": True, "hour": settings.daily_hour})
                if not st.get("enabled", True):
                    continue
                now = datetime.now(user_tz(uid))
                today = now.strftime("%Y-%m-%d")
                if now.hour >= int(st.get("hour", settings.daily_hour)) and not db.daily_get_by_date(uid, today):
                    lang = db.kv_get(uid, "language", "en")
                    await build(uid, today, lang)
        except Exception:
            log.exception("daily scheduler error")
        await asyncio.sleep(60)
