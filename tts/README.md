# TTM voice service

Chatterbox text-to-speech in a container, for TTM's spoken replies. Normally started from `../backend` with
`docker compose --profile voice up -d`.

* `POST /synthesize {"text", "voice"}` returns raw 24 kHz PCM16, one sentence at a time. `GET /voices`, `GET /health`.
* GPU: any NVIDIA card with CUDA 12.8-compatible driver (GTX 10-series to RTX 50-series). About 4 GB VRAM.
* Model: `ResembleAI/chatterbox` (MIT), downloaded on first start into the `/cache` volume.
* Licence note: this service uses the MIT-licensed `chatterbox-tts` package directly. Do not swap in third-party Chatterbox API
  wrappers without checking their licences (some are AGPL).
* Voice cloning needs the owner's consent. Output carries Resemble's Perth watermark, which this service leaves in place.
