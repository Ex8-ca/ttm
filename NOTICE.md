# TTM — notices

**TTM is an independent project. It is not affiliated with, endorsed by, or sponsored by Based Hardware or Omi.**
"Omi" is a trademark of its respective owner and is used here only to describe compatible hardware.

## Upstream attribution (MIT)

Portions of this software are derived from [Omi](https://github.com/BasedHardware/omi),
Copyright (c) 2024 Based Hardware Contributors, used under the MIT License. The upstream license text is in
[LICENSE](LICENSE) and must be kept with every copy or substantial portion of this software.

## What was changed

User-facing name, package identifier, logos, icons, illustrations, onboarding imagery, user-visible text and links were
replaced. Third-party analytics, session replay and support-chat SDKs are disabled (see `app/lib/brand.dart`).
Internal code identifiers still carry upstream names (for example `package:omi/...`) to keep the code mergeable.

## Fonts and bundled components

* **Space Grotesk** (text) and **JetBrains Mono** (times, data and labels) are bundled in `app/assets/fonts` under the
  SIL Open Font License 1.1. Their licence texts are shipped beside the font files (`OFL-SpaceGrotesk.txt`,
  `OFL-JetBrainsMono.txt`).
* **Chatterbox** (Resemble AI, MIT) powers spoken replies in the optional `tts/` voice service. Its output carries an inaudible
  watermark that this project leaves in place.
