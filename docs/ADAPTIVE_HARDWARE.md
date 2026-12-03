# Adaptive inference in Relay

For native macOS or Linux, set `MODEL_HARDWARE_MODE` in the private Relay environment to enable adaptive admission on the local gateway. A single Relay process shares the controller across its agents. Model selection can respond to workload, available RAM or GPU memory, installed and loaded models, context, capability and the existing task budget. Relay uses the largest applicable device capacity when checking accelerators and leaves device placement to the inference engine. Compose uses its existing per-service limits. The web app container's memory and device visibility cannot establish the available capacity of the separate inference container.

## Native macOS setup

The inspected MacBook Pro (Mac15,9) has an M3 Max, 16 CPU cores, 40 GPU cores, 64 GiB of unified memory and Metal support. The power source was AC, free storage was about 97 GiB, and the native thermal sensor reported nominal. Native Ollama 0.40.19 listed `qwen2.5:7b` (Q4_K_M, `845dbda0ea48`), `qwen3.6:27b` (NVFP4, `fb512b7f3368`) and `gemma4:31b-it-qat` (Q4_0, `e0812a55773b`), with an empty loaded-model list at the time of inspection. This is a T3 host. Resource availability is sampled again when Relay runs.

For an initialized local Relay checkout with Ollama already running, apply these values in its private `.env` and restart with `./scripts/start`. For a new checkout, first run `./scripts/setup`. Keep Ollama native on Apple Silicon and compare the actual device placement with `ollama ps` during an authorized model run.

```dotenv
MODEL_PROVIDER=local
MODEL_LOCAL_URL=http://127.0.0.1:11434/v1
MODEL_LOCAL_NAME=qwen2.5:7b
MODEL_LOCAL_ENGINE=ollama
MODEL_HARDWARE_MODE=balanced
MODEL_CONTEXT_TOKENS=4096
MODEL_LOCAL_MAX_PARALLEL=1
MODEL_ENGINE_PARALLEL=1
MODEL_CLOUD_MODE=local-only
```

Keep existing model and role mappings that still apply. Relay passes the context cap to native Ollama on each request and sets a short idle retention on cold loads. `MODEL_ENGINE_PARALLEL` declares the engine's available slots for KV accounting. Review the actual engine setting before increasing it or `MODEL_LOCAL_MAX_DISTINCT_MODELS`. For other compatible engines, configure the runtime context limit separately. This setup can use the installed 7B model for routine requests and consider either installed 27B/31B model for suitable heavier work. [Ollama chat API](https://docs.ollama.com/api/chat) · [Ollama concurrency](https://docs.ollama.com/faq#how-does-ollama-handle-concurrent-requests)

Run `.venv/bin/python -m scripts.hardware` to inspect local inference status. The authenticated `GET /api/session` model status exposes the hardware snapshot, policy, model inventory and cloud eligibility. Unknown values reflect unreadable or unsupported sensors or inventory. A successful inventory probe establishes installed and loaded state at that moment. It takes an inference run to establish that a model answers correctly with the current engine. Take a copy of the private configuration before changing it. To restore the previous behavior, restore that copy, return to the previous committed feature revision, and restart Relay with the same data directory.

Choose `auto` for hardware and workload adaptation, `eco` for reduced local work, `balanced` for general use, `performance` for more concurrency when capacity permits, or `maximum-intelligence` for quality-oriented routing. An optional `MODEL_HARDWARE_PROFILE` sets the desired tier. Admission still checks the current memory and engine limits.

## Reference profiles and candidates

The profiles use effective capacity. Host memory, the largest usable accelerator, unified memory, workload and engine configuration can yield different limits for two computers with the same installed RAM. The table gives starting candidates for a short context on a suitable target. Check live fit before using an artifact, particularly near a threshold. A recommendation does not download weights. If an appropriate tag is missing, review its size and run `ollama pull <exact-tag>` explicitly.

| Tier | Memory reference | Example Ollama candidates |
| --- | --- | --- |
| T0 Cloud Assisted | 8–12 GiB | `qwen3:1.7b` for simple prompts. [Ollama tag](https://ollama.com/library/qwen3:1.7b) |
| T1 Lightweight | 16 GiB | `qwen2.5:7b` or `gemma4:e2b-it-qat`. [Qwen tag](https://ollama.com/library/qwen2.5:7b) · [Gemma tag](https://ollama.com/library/gemma4:e2b-it-qat) |
| T2 Balanced | 24–32 GiB | `qwen3:14b` when an accelerator has suitable capacity, with a 7B fallback. [Ollama tag](https://ollama.com/library/qwen3:14b) |
| T3 Advanced | 48–64 GiB | `qwen3.6:27b`, `gemma4:31b-it-qat` or `qwen3.6:35b-a3b-q4_K_M`. The MoE needs memory for its full weights. [27B](https://huggingface.co/Qwen/Qwen3.6-27B) · [Gemma QAT tag](https://ollama.com/library/gemma4:31b-it-qat) · [35B-A3B tag](https://ollama.com/library/qwen3.6:35b-a3b-q4_K_M) |
| T4 Professional | 96–128 GiB | `gpt-oss:120b` MXFP4 on an accelerator that fits it, or a qualified 27B/35B model with room for longer contexts and concurrent requests. [OpenAI release](https://openai.com/index/introducing-gpt-oss/) · [Ollama tag](https://ollama.com/library/gpt-oss:120b) |
| T5 AI Server | 192+ GiB | `qwen3:235b` on a sufficiently large device or unified memory system. Multiple discrete devices require an engine configuration validated for that model. [Ollama tag](https://ollama.com/library/qwen3:235b) |

The [bundled catalog](../models/local_catalog.json) records upstream tags and quantization references, estimated memory before KV cache, separate KV cost per 1,024 context tokens, candidate capability tags and advisory tiers. The two Qwen3.6 models offer engine-specific thinking controls. The `qwen3.6:27b` registry alias can select different quantization artifacts on different engines, so record the local digest for validation. The catalog keeps estimated routing order in `priority` and leaves benchmark quality and latency empty. The historical Qwen2.5-7B evaluation has its own [audit record](../AUDIT_REPORT.md). [Qwen3.6 documentation](https://huggingface.co/Qwen/Qwen3.6-27B) · [Ollama Qwen3.6 registry](https://ollama.com/library/qwen3.6/tags)

The Qwen3 release lists Hebrew among its supported languages. Measure Hebrew accuracy and structured output on the exact local artifact before setting a measured quality score. [Qwen3 release](https://qwenlm.github.io/blog/qwen3/)

Use `MODEL_LOCAL_CATALOG` to add or override rows by model ID for new quantizations, engines, or locally measured profiles. The original array and version-1 object syntax still work. Use `null` for unmeasured `quality` and `latency_ms`, `evidence: "measured"` with a `measurement_ref` for recorded measurements, and `available` as an operator declaration for engines without live inventory. Keep the effective context and memory limits within those confirmed on the target.

## Optional external inference

Use a private environment variable for an existing API key. Configure a free-only OpenRouter selector and a bounded quota. A currently listed explicit `:free` model can be configured as another route when a known model is preferable to the provider's free router.

```dotenv
MODEL_CLOUD_MODE=hybrid-free
MODEL_CLOUD_ENDPOINTS=[{"id":"openrouter-free","url":"https://openrouter.ai/api/v1","model":"openrouter/free","key_env":"OPENROUTER_API_KEY","input_usd_per_mtok":"0","output_usd_per_mtok":"0","requests_per_minute":10,"requests_per_day":50}]
```

The owner can review one request with `.venv/bin/python -m scripts.external --cloud-route openrouter-free --max-usd 0`. The CLI shows the destination and exact payload before requiring confirmation. A different route needs its own approval. Free modes admit explicit zero pricing together with an enforced free-only selector. OpenRouter can select a different upstream model for each `openrouter/free` call. Use a currently listed named `:free` selector when the approval needs a particular model. Cloud quotas and circuit state are shared inside a running Relay gateway. They reset on process restart, including across separate owner CLI invocations. Provider limits still apply. [Free models](https://openrouter.ai/collections/free-models) · [Limits](https://openrouter.ai/docs/api/reference/limits) · [Privacy](https://openrouter.ai/privacy)

`free-cloud-only` disables local inference. `local-only` and `offline` disable external inference in the model gateway. Web search and other network integrations retain their own controls. `hybrid-free` and `hybrid-paid` keep the local route eligible and permit external inference only when the existing approval and budget rules allow it.

Add `--local-first` in hybrid mode to try local inference and dispatch the reviewed request only if the local path fails. Ordinary chat, repository, memory and agent requests retain their local-only payload policies. The owner CLI can send to the single cloud route it presented. For host-wide network isolation, govern outbound access at the host and run a trusted local Ollama with cloud features disabled.

Gemini, NVIDIA and Groq offer compatible interfaces with account-dependent access and terms. Consider Gemini's documented free-tier data use, Groq's key/project limits and NVIDIA's endpoint access when evaluating a provider. Treat introductory credits and an unknown price as separate from zero-priced dispatch. Put these endpoints in `hybrid-paid` only after confirming prices and obtaining authorization. [Gemini compatibility](https://ai.google.dev/gemini-api/docs/openai) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [NVIDIA NIM catalog](https://build.nvidia.com/explore/discover) · [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Groq data policy](https://console.groq.com/docs/your-data)

Keep model weights, API keys and benchmark inputs outside Git. Use a sanitized evaluation set when comparing models and record the artifact digest, engine version, hardware, context, concurrency, checks, first-token latency and peak memory. Run one lightweight smoke test before any larger evaluation on new hardware. [Relay benchmark guide](../BENCHMARK_GUIDE.md)
