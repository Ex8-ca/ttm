# TTM (Talk to Me) — working title

A self-hosted AI wearable companion. Phone app (Flutter, Android first) + a backend you run yourself
(Docker, local network or tailnet). Your audio, transcripts and AI keys stay with you. Planned as a one-time-fee product.

> **TTM is an independent project. It is not affiliated with, endorsed by, or sponsored by Based Hardware or Omi.**
> "Omi" is a trademark of its respective owner and is used here only to describe compatible hardware.
> The name "Talk to Me" has **not** been trademark-cleared.

## Status: early / pre-alpha

- `app/` — Flutter app, derived from the MIT-licensed [Omi](https://github.com/BasedHardware/omi) mobile app (see [NOTICE.md](NOTICE.md)).
  Rebranded; third-party analytics/support SDKs hard-disabled (`app/lib/brand.dart`); hosted plans/referrals removed.
  Transcription is **My server** (your Docker/tailnet backend) or **On device** only.
- `selfhost/` — development tooling: a logging stub backend, a contract generator that derives valid responses from the
  app's own wire models, and a build script. The real backend is not written yet.

## Dev quick start (Linux)

Needs Flutter >= 3.44.5, JDK 21 (with `javac`), Android SDK 36 + NDK 28.2.

```bash
cd selfhost
bash build-app.sh <tailnet-or-LAN-ip> 8794      # builds app-dev-debug.apk against the stub on that host
```

The `dev` flavor signs in through the Firebase **Auth emulator** (`selfhost/firebase.json`) using placeholder
local config; no Google Cloud account is used. Replace this with real auth before any release.

## Licence

The upstream MIT licence and copyright notice are in [LICENSE](LICENSE) and must be kept. Our additions: see NOTICE.md.
