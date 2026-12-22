# What local story planning and captions need to run

Research for [#186](https://github.com/XiaoyingLu/video-edit-agent/issues/186), part of [#184](https://github.com/XiaoyingLu/video-edit-agent/issues/184). Checked on 2026-12-22 against `main` at `a5f05b3`. It lists facts and trade-offs and makes no choice. Nothing was downloaded or run.

## Summary

- **Planning models are small enough to download.** Today's default, `qwen2.5:1.5b`, is 986 MB. Newer candidates are about 1.1 to 4.6 GB on Ollama's non-Mac builds. No source shows that any of them writes good story plans.
- **A schema guarantees shape, not sense.** Ollama can force JSON to follow a schema, but some of our rules are not enforced, and thinking models need care.
- **Captions are the lighter job.** The current default, Whisper `small`, is a 486 MB download. Its published peak is 1,477 MB of RAM, taking 1m42s for 13 minutes of audio on a desktop Intel CPU.
- **On a Mac, Ollama in Docker cannot use the GPU.** Ollama installed natively can. Our Compose setup therefore plans on the CPU on every Mac.
- **Speed and total memory on an ordinary laptop are not published.** They must be measured, as must plan quality.

## What the repo does today

| Job | Current behaviour | Source |
| --- | --- | --- |
| Planning | `qwen2.5:1.5b` through Ollama, sending a JSON schema in `format` | [config.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/config.py), [ollama_client.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/editing/ollama_client.py) |
| Captions | faster-whisper, `small`, CPU, `int8`, segment times only | [pipeline.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/transcription/pipeline.py), [whisper_backend.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/transcription/whisper_backend.py) |
| Where it runs | Ollama and the app both run in Docker, with one model loaded at a time | [docker-compose.yml](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/docker-compose.yml) |
| Memory check | Repo estimates: 2.5 GB for a 1.5B planner, 3 GB for Whisper `small`, 6 GB for the 3B vision model | [resource_manager.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/resource_manager.py) |

The memory check reads Linux files, so it finds nothing and is skipped when Python runs natively on macOS. It also has no entry for 2B or 4B text models, which fall back to 6 GB ([resource_manager.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/resource_manager.py)).

## 1. Text models for story planning

Download sizes come from the linked Ollama pages. Where a page shows two sizes, the first is the GGUF build and the second is the Apple (MLX) build; I inferred that from the individually named tags.

| Model | Download | License | Published memory figure | What its maker says about structured output |
| --- | --- | --- | --- | --- |
| **`qwen2.5:1.5b`** (baseline) | [986 MB](https://ollama.com/library/qwen2.5/tags) | [Apache 2.0](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) | [1.18 GB at 1 input token, 1.66 GB at 6,144](https://qwen.readthedocs.io/en/v2.5/benchmark/speed_benchmark.html) (GPTQ 4-bit on a server GPU, not Ollama) | ["Significant improvements" in JSON output](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) |
| `qwen2.5:3b` | [1.9 GB](https://ollama.com/library/qwen2.5/tags) | [Non-commercial only](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE) | Not checked further | [Same claim](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) |
| `lfm3:1.7b` | [1.1 / 1.7 GB](https://ollama.com/library/lfm3/tags) | [LFM license: no commercial use at or above $10M yearly revenue](https://huggingface.co/LiquidAI/LFM3-1.7B/blob/main/LICENSE) | [2.25 GB](https://huggingface.co/LiquidAI/LFM3-1.7B) (test A) | [Designed for structured output; IFStruct 93.72](https://huggingface.co/LiquidAI/LFM3-1.7B) |
| `granite4.2:3b` | [2.2 GB](https://ollama.com/library/granite4.2/tags) | [Apache 2.0](https://huggingface.co/ibm-granite/granite-4.2-3b) | None found | [Trained on structured output](https://huggingface.co/ibm-granite/granite-4.2-3b) |
| `qwen3:4b-instruct` | [2.5 GB](https://ollama.com/library/qwen3/tags) | [Apache 2.0](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) | None found | No specific claim found; [never thinks first](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) |
| `qwen3.5:2b` | [2.7 / 3.1 GB](https://ollama.com/library/qwen3.5/tags) | [Apache 2.0](https://huggingface.co/Qwen/Qwen3.5-2B) | None found | No specific claim found; [does not think by default, and can loop when it does](https://huggingface.co/Qwen/Qwen3.5-2B) |
| `ministral-3:3b` | [3.0 GB](https://ollama.com/library/ministral-3/tags) | [Apache 2.0](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512) | [Fits in 8 GB of VRAM at 8-bit](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512) | [Native JSON output](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512) |
| `qwen3.5:4b` | [3.3 / 4.0 GB](https://ollama.com/library/qwen3.5/tags) | [Apache 2.0](https://huggingface.co/Qwen/Qwen3.5-4B) | [5.16 GB](https://huggingface.co/LiquidAI/LFM3-1.7B) (test A) | [IFStruct 87.05](https://huggingface.co/LiquidAI/LFM3-1.7B), as measured by Liquid AI |
| `gemma4:e2b` | [4.6 / 7.5 GB](https://ollama.com/library/gemma4/tags) | [Apache 2.0](https://ai.google.dev/gemma/docs/gemma_4_license) | [2.9 GB at 4-bit, weights only](https://ai.google.dev/gemma/docs/core) | [Structured tool use](https://huggingface.co/google/gemma-4-E2B-it) |

**Test A** is Liquid AI's own test: peak memory on an Apple M5 Max, 32K context, 4-bit files in llama.cpp ([model card](https://huggingface.co/LiquidAI/LFM3-1.7B)). That is a high-end laptop, and Liquid AI makes LFM3, so its comparisons are not independent. IFStruct is a structured-output score from the same card, not a test of our schema.

This is a shortlist, not every small model on Ollama.

### How reliable is schema output?

- Ollama enforces a JSON schema passed in `format`. It still advises putting the schema in the prompt, validating the result and lowering the temperature ([Ollama docs](https://docs.ollama.com/capabilities/structured-outputs)). Our planning prompt does not include the schema itself ([planning_generation.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/editing/planning_generation.py)).
- On the llama.cpp engine, unsupported schema features are skipped silently. Minimum and maximum work for whole numbers but not decimals ([llama.cpp docs](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md)). Our decimal duration limits can therefore still fail validation ([planning_schemas.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/editing/planning_schemas.py)).
- The schema treats scene IDs as free text, so a model can invent them. The repo already drops unknown IDs afterwards ([story_proposal.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/story_proposal.py)).
- On thinking models, Ollama applies the schema only after the thinking ends. If such a model answers without thinking, the output is not constrained ([Ollama PR 18479](https://github.com/ollama/ollama/pull/18479)). [Granite 4.2](https://huggingface.co/ibm-granite/granite-4.2-3b), [Qwen3.5 4B](https://huggingface.co/Qwen/Qwen3.5-4B) and [LFM3](https://huggingface.co/LiquidAI/LFM3-1.7B) think by default. Our client never sends Ollama's [`think` setting](https://docs.ollama.com/capabilities/thinking) ([ollama_client.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/editing/ollama_client.py)).
- Ollama's Apple engine used to ignore schemas silently ([issue 17933](https://github.com/ollama/ollama/issues/17933)). Support arrived in [v0.33.1](https://github.com/ollama/ollama/releases/tag/v0.33.1), and fixes for thinking models in [v0.34.4](https://github.com/ollama/ollama/releases/tag/v0.34.4). A report of output that never finishes on that engine was closed with a maintainer calling the behaviour standard ([issue 18567](https://github.com/ollama/ollama/issues/18567)).

### Context length also costs memory

- With under 24 GiB of VRAM, Ollama defaults to 4K tokens of context, and raising it uses more memory ([Ollama docs](https://docs.ollama.com/context-length)).
- Story proposals ask for 8,192 tokens ([story_proposal.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/story_proposal.py)). Storyboard planning sets no length, so it gets the server default ([planning_generation.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/editing/planning_generation.py)). Whether 4K is enough there is untested.

## 2. Speech-to-text for captions

### Whisper

All Whisper models below are [MIT licensed](https://github.com/openai/whisper#license). The code lists [100 languages](https://github.com/openai/whisper/blob/main/whisper/tokenizer.py), but strong results are claimed for only [about ten](https://huggingface.co/openai/whisper-small), and accuracy varies widely by language.

| Model | faster-whisper download | whisper.cpp memory | OpenAI's VRAM figure |
| --- | --- | --- | --- |
| `tiny` | [78 MB](https://huggingface.co/Systran/faster-whisper-tiny) | ~273 MB | ~1 GB |
| `base` | [148 MB](https://huggingface.co/Systran/faster-whisper-base) | ~388 MB | ~1 GB |
| **`small`** (current) | [486 MB](https://huggingface.co/Systran/faster-whisper-small) | ~852 MB | ~2 GB |
| `medium` | [1.53 GB](https://huggingface.co/Systran/faster-whisper-medium) | ~2.1 GB | ~5 GB |
| `turbo` | [1.62 GB](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo) | Not listed | ~6 GB |
| `large-v3` | [3.09 GB](https://huggingface.co/Systran/faster-whisper-large-v3) | ~3.9 GB | ~10 GB |

Memory sources: [whisper.cpp](https://github.com/ggml-org/whisper.cpp#memory-usage) and [OpenAI](https://github.com/openai/whisper#available-models-and-languages). The columns describe different software, so do not compare across them.

**Speed of our current setup.** faster-whisper publishes 1m42s and 1,477 MB for `small`, `int8`, on 13 minutes of audio, using 8 threads of a desktop Intel i7-12700K. Batching cuts that to 51s but uses 3,608 MB ([benchmark](https://github.com/SYSTRAN/faster-whisper#small-model-on-cpu)). No laptop figure is given.

**Timing.**
- faster-whisper returns segment times by default and word times with `word_timestamps=True` ([docs](https://github.com/SYSTRAN/faster-whisper#word-level-timestamps)). We do not turn that on, so captions cut mid-sentence are split by estimate ([subtitles.py](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/src/video_edit_agent/subtitles.py)).
- Both [OpenAI's command line](https://github.com/openai/whisper/blob/main/whisper/transcribe.py) and [whisper.cpp](https://github.com/ggml-org/whisper.cpp#word-level-timestamp-experimental) label word times experimental.

**Known faults.** Whisper can write words nobody said, and can repeat itself ([model card](https://huggingface.co/openai/whisper-small)). People need to be able to correct captions.

**Mac GPU.**
- whisper.cpp runs fully on the Apple GPU ([README](https://github.com/ggml-org/whisper.cpp)).
- CTranslate2, the engine under faster-whisper, added experimental Apple GPU support in [v4.9.0](https://github.com/OpenNMT/CTranslate2/releases/tag/v4.9.0) (November 2026). It needs `device="mps"`; `auto` still picks the CPU ([hardware docs](https://github.com/OpenNMT/CTranslate2/blob/master/docs/hardware_support.md)). faster-whisper [allows that version](https://github.com/SYSTRAN/faster-whisper/blob/master/requirements.txt), but I found no statement that it is tested with it.

### Alternatives

| Model | Size | Languages | Timing | License | Trade-off |
| --- | --- | --- | --- | --- | --- |
| [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) | 2.5 GB, or 714 MB at 8-bit | 25 European | Word and segment | CC BY 4.0 (credit required) | Needs at least 2 GB of RAM. Card lists Linux and NVIDIA GPUs; NVIDIA's separate [C++ runtime](https://github.com/NVIDIA/NeMo-Speech.cpp) also covers macOS |
| [Qwen3-ASR 0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) | 1.88 GB, plus [1.84 GB](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) for timing | 30, plus 22 Chinese dialects | Only with the second model: 11 languages, up to 5 minutes at a time | Apache 2.0 | Two models to load; examples target NVIDIA GPUs |
| [Moonshine](https://github.com/moonshine-ai/moonshine) | Varies | 10 | Not confirmed | MIT, except older non-English models | Built for live speech |

## 3. Docker on a Mac

- **No GPU in containers.** Docker Desktop's GPU support for containers is [Windows with WSL 2 only](https://docs.docker.com/desktop/features/gpu/). Ollama says the same: [no GPU acceleration in Docker Desktop on macOS](https://docs.ollama.com/faq#how-do-i-use-ollama-with-gpu-acceleration-in-docker).
- **Memory is capped.** Docker's virtual machine gets [half the computer's memory by default](https://docs.docker.com/desktop/settings-and-maintenance/settings/). By arithmetic that is 4 GB on an 8 GB Mac and 8 GB on a 16 GB Mac, shared by Ollama, the app and rendering.
- **Docker's own exception.** Docker Model Runner uses the Apple GPU, because on macOS its engine [runs outside a container](https://docs.docker.com/ai/model-runner/) ([Metal support](https://docs.docker.com/ai/model-runner/inference-engines/)). It is a different service from Ollama, so our client would need checking against it.
- **License.** Docker Desktop is free for personal use, education, non-commercial open source and [businesses with under 250 employees and under $10M revenue](https://docs.docker.com/desktop/setup/install/mac-install/).

### What native Ollama changes

| | Ollama in Docker (today) | Ollama installed on the Mac |
| --- | --- | --- |
| GPU | [None](https://docs.ollama.com/faq#how-do-i-use-ollama-with-gpu-acceleration-in-docker) | [Yes on Apple M series; Intel Macs are CPU only](https://docs.ollama.com/macos) |
| Memory | Docker's limit | The Mac's own memory |
| Setup | Starts with Compose | A separate app to install; needs [macOS 14 or newer](https://docs.ollama.com/macos) |
| Reaching it | Private Compose network | Containers can use [`host.docker.internal`](https://docs.docker.com/desktop/features/networking/networking-how-tos/), but Compose [hard-codes](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/docker-compose.yml) the container address |
| Engine | llama.cpp builds | Supported models use Apple's MLX [by default since v0.40.0](https://github.com/ollama/ollama/releases/tag/v0.40.0), often with a larger download |

Two consequences follow. The same model name can run on a different engine on each setup, so results need testing on both. And with Ollama outside Docker, the app's memory check would measure Docker's memory, not the memory Ollama uses.

Moving Ollama does not speed up captions. Whisper runs in the app container, so it stays on the CPU unless that also runs natively.

## 4. Published or needs measuring

| Published | Must be measured on real hardware |
| --- | --- |
| Download sizes, licenses, languages | Planning time for a real project, on CPU in Docker and on native Ollama |
| Whisper `small` time and memory on one desktop Intel CPU | Caption time on Apple M-series and ordinary Intel or AMD laptops |
| whisper.cpp memory by model size | Peak memory with Docker, the app, a model and a render together, on 8 GB and 16 GB machines |
| Peak memory at 32K context for LFM3 and Qwen3.5 4B on an M5 Max | Memory for each candidate at our 8,192-token context |
| General structured-output scores | How often each model passes our schemas first time, and whether people like the plans |
| That Docker on macOS has no container GPU | How much faster native Ollama is for our prompts |
| That word timestamps exist | Whether they are accurate enough for captions, by language |

The repo's memory estimates are its own numbers, not vendor figures. The existing [benchmark guide](https://github.com/XiaoyingLu/video-edit-agent/blob/a5f05b3/docs/model-benchmarking.md) covers vision models only, so planning and captions have no measuring script described there.

## Not confirmed

- Whether 8 GB laptops can run the full flow. No source covers this combination.
- Whether faster-whisper works well with CTranslate2's new Apple GPU support.
- Whether Moonshine gives word timestamps, and its download sizes.
- How the Apple-engine schema fixes behave with our schemas.
