#!/usr/bin/env python3
"""Stream a 16 kHz mono 16-bit WAV to /v4/listen the way the app does, print what comes back.
Usage: stream_wav.py <wav> [--url ws://127.0.0.1:8796] [--speed 4] [--timeout 8] [--codec pcm16]"""
import argparse, asyncio, base64, json, time, wave

import websockets


def token(uid="test-user"):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return b({"alg": "none"}) + "." + b({"uid": uid, "sub": uid}) + "."


async def main(a):
    w = wave.open(a.wav)
    assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, "need 16k mono 16-bit"
    frames = w.readframes(w.getnframes())
    step = 640  # 20 ms
    url = f"{a.url}/v4/listen?language=en&sample_rate=16000&codec={a.codec}&conversation_timeout={a.timeout}"
    t0 = time.time()
    async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {token(a.uid)}"}, max_size=None) as ws:
        async def rx():
            try:
                async for m in ws:
                    j = json.loads(m)
                    if isinstance(j, list):
                        for s in j:
                            print(f"[{time.time()-t0:5.1f}s] SEGMENT {s['start']:6.1f}-{s['end']:6.1f} user={s['is_user']} {s.get('person_id','')} | {s['text']}")
                    else:
                        if j.get("type") == "memory_created":
                            m_ = j["memory"]; st = m_["structured"]
                            print(f"[{time.time()-t0:5.1f}s] CONVERSATION {m_['id']}\n   title: {st['title']}\n   emoji: {st['emoji']}  category: {st['category']}\n   overview: {st['overview']}\n   actions: {st['action_items']}\n   segments: {len(m_['transcript_segments'])}")
                        else:
                            print(f"[{time.time()-t0:5.1f}s] EVENT {j}")
            except websockets.ConnectionClosed:
                pass
        r = asyncio.create_task(rx())
        if a.codec.startswith("opus"):
            import opuslib
            enc = opuslib.Encoder(16000, 1, opuslib.APPLICATION_AUDIO)
            for i in range(0, len(frames) - 639, 640):          # 320 samples = 20 ms
                await ws.send(enc.encode(frames[i:i + 640], 320))
                await asyncio.sleep(0.02 / a.speed)
        else:
            for i in range(0, len(frames), step * 2):
                await ws.send(frames[i:i + step * 2])
                await asyncio.sleep(0.02 / a.speed)
        print(f"[{time.time()-t0:5.1f}s] audio sent; waiting {a.timeout + 12}s for the conversation to finalize")
        await asyncio.sleep(a.timeout + 12)
        await ws.close()
        await r

if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("wav"); p.add_argument("--url", default="ws://127.0.0.1:8796")
    p.add_argument("--speed", type=float, default=4); p.add_argument("--timeout", type=int, default=8)
    p.add_argument("--codec", default="pcm16"); p.add_argument("--uid", default="test-user")
    asyncio.run(main(p.parse_args()))
