<!--
  ==============================================================================
   Script Name      : THIRD-PARTY-NOTICES.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.1.1
   Description      : Third-party software UVT uses or bundles, with licences
                      and links, and how to credit UVT when reusing it.
   Requirements     : none (documentation)
   Associated Files : LICENSE, NOTICE, requirements.txt, Dockerfile,
                      scripts/build_portable.ps1, scripts/build_brand.py
  ==============================================================================
-->
# Third-party notices

UVT's own code is licensed under the [Apache License 2.0](LICENSE). It stands on
the work below. None of it is copied into this repository; the installers fetch
it from its official source, and two builds bundle some of it (marked).

| Software | Used for | Licence | Bundled in |
|---|---|---|---|
| [Python](https://www.python.org/) | Runs UVT | PSF License 2.0 | Portable ZIP, Docker image |
| [OpenAI Whisper](https://github.com/openai/whisper) | Speech-to-text, on your device | MIT | Portable ZIP, Docker image |
| [PyTorch](https://pytorch.org/) | Runs Whisper | BSD-3-Clause | Portable ZIP, Docker image |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Downloads the video's audio | Unlicense | Portable ZIP, Docker image |
| [cryptography](https://github.com/pyca/cryptography) | Encrypts saved API keys | Apache-2.0 or BSD-3-Clause | Portable ZIP, Docker image |
| [FFmpeg](https://ffmpeg.org/) | Audio conversion | LGPL-2.1-or-later (portable build from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)); Debian package in Docker | Portable ZIP, Docker image |
| [Inter](https://rsms.me/inter/) by Rasmus Andersson | Logo lettering (converted to outlines) | SIL Open Font License 1.1 | Logo images |
| [Termux](https://termux.dev/) and Termux:API | Android integration (optional) | Their own open-source licences; installed separately | No |

Every package's own licence file ships with it inside the portable ZIP
(`python\Lib\site-packages\*\LICENSE*`, `ffmpeg\LICENSE.txt`) and the Docker image.

AI models and search services are reached over their public APIs with your own
key. Their terms of service apply to what you send them; UVT is not affiliated
with any of them. Product names are trademarks of their owners and are used
only to say which service UVT talks to.

## Crediting UVT

If you fork, ship or build on UVT, the Apache-2.0 licence asks you to:

1. Keep `LICENSE` and `NOTICE` with your copy.
2. Say in your copy which files you changed.
3. Keep the author line in file headers: `Rocky Cooper (id10tmau5)`. Add your
   own name beside it for your changes rather than replacing it.

A link back is welcome but not required, for example:
`Based on [UVT Fact Checker](https://github.com/id10tmau5/uvt-fact-checker) by Rocky Cooper (id10tmau5).`

The logo and banner in `assets/brand/` are part of the project and may be used
to refer to UVT. Please do not use them for a fork in a way that suggests it is
the original project.

Reports UVT writes are yours. They quote a third-party video's transcript, so
the video's creator keeps the rights to their words.
