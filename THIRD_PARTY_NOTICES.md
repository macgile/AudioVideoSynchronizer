# Third-party components and license notices

The application source archive contains no Python runtime, third-party wheels, models, FFmpeg binaries or CUDA DLLs. Setup obtains them from their upstream sources or reuses compatible user-provided resources. These components remain subject to their own licenses. The declarations below are based on the pinned manifests and package metadata; they are not a license grant for the application itself.

## Runtime and tools

| Component | Source | Declared license |
|---|---|---|
| CPython 3.12.9 | [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | PSF License; build tooling MPL-2.0 |
| WinPython 3.12.9 dot (fallback) | [WinPython](https://github.com/winpython/winpython) | MIT; CPython PSF License |
| FFmpeg / FFprobe 6.1.1 full shared | [GyanD release](https://github.com/GyanD/codexffmpeg/releases/tag/6.1.1) | GPLv3 build, as declared in the manifest |
| NVIDIA cuBLAS 12.4.5.8 (optional) | [PyPI distribution](https://pypi.org/project/nvidia-cublas-cu12/12.4.5.8/) | NVIDIA proprietary license |
| Whisper large-v3-turbo CT2 | [Model repository](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo) · [OpenAI model](https://huggingface.co/openai/whisper-large-v3-turbo) | MIT (declared by upstream) |
| Silero VAD | [Silero VAD](https://github.com/snakers4/silero-vad), supplied by Faster-Whisper | MIT |

FFmpeg's pinned build release identifies its [upstream FFmpeg revision](https://github.com/FFmpeg/FFmpeg/commit/e38092ef93). See the [FFmpeg license and compliance guidance](https://www.ffmpeg.org/legal.html). That revision link is not a certification that the complete corresponding source and notices for all included libraries are available. Verify the applicable source, license and notice obligations before redistributing binaries. The NVIDIA wheel includes its own license; review the applicable NVIDIA terms before redistribution. Neither binary redistribution compliance nor model notice completeness is certified by this document.

## Python packages

Exact runtime versions and download checksums are pinned in `requirements.lock` and `bootstrap/manifests/DEPENDENCIES.json`. The downloaded distributions contain or refer to their upstream license texts. Preserve their copyright and license notices.

| Package | Version | Declared license (summary) |
|---|---|---|
| [anyio](https://pypi.org/project/anyio/4.9.0/) | 4.9.0 | MIT |
| [av](https://pypi.org/project/av/17.0.1/) | 17.0.1 | BSD-3-Clause |
| [certifi](https://pypi.org/project/certifi/2025.1.31/) | 2025.1.31 | MPL-2.0 |
| [click](https://pypi.org/project/click/8.4.2/) | 8.4.2 | BSD-3-Clause |
| [colorama](https://pypi.org/project/colorama/0.4.6/) | 0.4.6 | BSD |
| [ctranslate2](https://pypi.org/project/ctranslate2/4.7.1/) | 4.7.1 | MIT |
| [faster-whisper](https://pypi.org/project/faster-whisper/1.2.1/) | 1.2.1 | MIT |
| [filelock](https://pypi.org/project/filelock/3.18.0/) | 3.18.0 | Unlicense |
| [flatbuffers](https://pypi.org/project/flatbuffers/25.2.10/) | 25.2.10 | Apache-2.0 |
| [fsspec](https://pypi.org/project/fsspec/2025.3.0/) | 2025.3.0 | BSD-3-Clause |
| [h11](https://pypi.org/project/h11/0.16.0/) | 0.16.0 | MIT |
| [hf-xet](https://pypi.org/project/hf-xet/1.5.1/) | 1.5.1 | Apache-2.0 |
| [httpcore](https://pypi.org/project/httpcore/1.0.9/) | 1.0.9 | BSD-3-Clause |
| [httpx](https://pypi.org/project/httpx/0.28.1/) | 0.28.1 | BSD-3-Clause |
| [huggingface_hub](https://pypi.org/project/huggingface_hub/1.22.0/) | 1.22.0 | Apache-2.0 |
| [idna](https://pypi.org/project/idna/2.10/) | 2.10 | BSD-like |
| [numpy](https://pypi.org/project/numpy/2.4.6/) | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| [onnxruntime](https://pypi.org/project/onnxruntime/1.27.0/) | 1.27.0 | MIT |
| [packaging](https://pypi.org/project/packaging/24.2/) | 24.2 | Apache-2.0 OR BSD-2-Clause (confirm package notices) |
| [protobuf](https://pypi.org/project/protobuf/6.30.1/) | 6.30.1 | BSD-3-Clause |
| [PyYAML](https://pypi.org/project/PyYAML/6.0.2/) | 6.0.2 | MIT |
| [sentencepiece](https://pypi.org/project/sentencepiece/0.2.0/) | 0.2.0 | Apache-2.0 |
| [setuptools](https://pypi.org/project/setuptools/76.1.0/) | 76.1.0 | MIT |
| [sniffio](https://pypi.org/project/sniffio/1.3.1/) | 1.3.1 | MIT OR Apache-2.0 |
| [tokenizers](https://pypi.org/project/tokenizers/0.22.2/) | 0.22.2 | Apache-2.0 |
| [tqdm](https://pypi.org/project/tqdm/4.67.1/) | 4.67.1 | MPL-2.0 AND MIT |
| [typing_extensions](https://pypi.org/project/typing_extensions/4.15.0/) | 4.15.0 | PSF-2.0 |

## Translation models

Translation models are obtained from [OPUS-MT / Helsinki-NLP](https://github.com/Helsinki-NLP/OPUS-MT-train) and [Tatoeba MT](https://github.com/Helsinki-NLP/Tatoeba-Challenge). They are converted locally to CTranslate2 int8. The catalog records CC-BY-4.0 for the native archives as a conservative attribution policy; some related Hugging Face model cards declare Apache-2.0 instead. Verify the license and attribution for each actual archive before redistributing converted artifacts. Conversion changes the model format and precision.

| Language pair | Source |
|---|---|
| FR → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/fr-en/opus-2020-02-26.zip) |
| DE → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/de-en/opus-2020-02-26.zip) |
| ES → EN | [Native model archive](https://object.pouta.csc.fi/Tatoeba-MT-models/spa-eng/opus-2021-02-19.zip) |
| IT → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/it-en/opus-2019-12-18.zip) |
| NL → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/nl-en/opus-2019-12-05.zip) |
| RU → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/ru-en/opus-2020-02-26.zip) |
| PL → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/pl-en/opus-2019-12-18.zip) |
| JA → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/ja-en/opus-2019-12-18.zip) |
| ZH → EN | [Native model archive](https://object.pouta.csc.fi/Tatoeba-MT-models/zho-eng/opus-2020-07-17.zip) |
| KO → EN | [Native model archive](https://object.pouta.csc.fi/Tatoeba-MT-models/kor-eng/opus-2020-06-17.zip) |
| AR → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/ar-en/opus-2019-12-18.zip) |
| PT → EN | [Native model archive](https://object.pouta.csc.fi/OPUS-MT-models/pt-en/opus-2019-12-05.zip) |

Full download identifiers, revisions, checksums and source links are retained in `bootstrap/manifests/`. Third-party names identify their respective projects; no endorsement is implied.
