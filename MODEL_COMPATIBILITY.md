# Local model compatibility and operation

The optional adaptive gateway uses the [versioned model catalog and hardware profiles](docs/ADAPTIVE_HARDWARE.md). Serving profiles below still configure the container engine and its hard resource limits.

The default installation uses Mock. One deployment runs one serving profile. The two Ollama profiles share the same Compose weights volume. The vLLM profile reads a separate Transformers snapshot. All three inference services listen only inside the private network and receive no Relay role keys, workspace, database or paid-provider credentials.

| Profile | Host and weights | Initial resource settings | Evidence |
| --- | --- | --- | --- |
| `cpu` / `ollama-cpu` | CPU on Linux or Docker Desktop, Ollama store or supported GGUF chat model | 4 CPUs, 8 GiB RAM, 256 PIDs, context 4,096, one resident model and one request per model | Earlier ARM64 Docker Desktop rehearsal completed a real Qwen 7B task with two calls in 24.21 s. [Measurement](AUDIT_REPORT.md) |
| `gpu` / `ollama-gpu` | Ubuntu with supported NVIDIA driver and Container Toolkit, same weights as CPU | CPU service limits plus one NVIDIA GPU | The manifest and device reservation were checked. Verify actual offload with `ollama ps` on the target. [Ollama GPU support](https://docs.ollama.com/gpu) |
| `vllm` / `vllm` | Ubuntu with compatible NVIDIA GPU and CUDA driver, flat local safetensors chat snapshot | 6 CPUs, 16 GiB host RAM, 1,024 PIDs, 2 GiB shared memory, context 4,096, two sequences, GPU allocation fraction 0.85 | Public v0.32.0 manifest metadata and normalized Compose settings were checked. This release supersedes a pin with known vulnerabilities. CUDA startup, kernel and model compatibility, throughput and capacity need a target-host run. [Image](https://hub.docker.com/r/vllm/vllm-openai/tags?name=v0.32.0) · [vLLM GPU installation](https://docs.vllm.ai/en/v0.32.0/getting_started/installation/gpu/) |

Both engines use versioned image digests in `compose.yaml`. The vLLM registry reported approximately 9.2 GB compressed for the amd64 image alone. Budget separately for layer extraction, weights, staging, runtime memory, the app and backups. Ollama uses MIT and vLLM uses Apache-2.0. Model licenses apply to each individual artifact. [Ollama license](https://github.com/ollama/ollama/blob/main/LICENSE) · [vLLM license](https://github.com/vllm-project/vllm/blob/v0.32.0/LICENSE)

## Candidate models

| Artifact | Packaging and use | Qualification |
| --- | --- | --- |
| `qwen2.5:7b` | 4.7 GB Q4_K_M, Apache-2.0. General worker or manager on Ollama. | Local CPU and Apple Silicon inference exercised. The earlier native benchmark produced 8/8 exact direct answers and 5/8 exact manager summaries in its final run. [Registry](https://ollama.com/library/qwen2.5:7b) · [Audit](AUDIT_REPORT.md) |
| `qwen2.5-coder:7b` | 4.7 GB Q4_K_M, Apache-2.0. Optional model for the software engineer. | Candidate for role-specific comparisons. Verify code tasks, English and Hebrew, including manager synthesis. [Registry](https://ollama.com/library/qwen2.5-coder:7b) |
| `qwen2.5:0.5b` | 398 MB Q4_K_M, Apache-2.0. Small candidate for a second resident model. | Compare its task quality and peak memory before adopting the route. [Registry](https://ollama.com/library/qwen2.5:0.5b) |
| `Qwen/Qwen2.5-7B-Instruct` | BF16 safetensors, Apache-2.0. Standard Qwen2 architecture with bundled tokenizer and chat template. | Upstream model candidate for vLLM. Approximately 15.2 GB for 7.62B parameters at 2 bytes each, before KV cache, workspace and runtime overhead. A 16 GB GPU at the default 0.85 fraction has insufficient space for these BF16 weights. [Model and revision](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/tree/a09a35458c702b33eeacc393d103063234e8bc28) |
| `Qwen/Qwen2.5-7B-Instruct-AWQ` | 4-bit AWQ safetensors, Apache-2.0. Candidate when BF16 exceeds available VRAM. | Check architecture support for the exact GPU and pinned runtime, then measure with the intended context and concurrency. [Model](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ) · [vLLM quantization matrix](https://docs.vllm.ai/en/v0.32.0/features/quantization/) |

## Stage and select Ollama models

Run the commands from the release checkout as the deployment owner. Initialize the private configuration first. On a protected server the examples assume the owner has access to the installed checkout, private settings and the local Docker socket. To select another private settings file, put `--env-file PATH` immediately after `scripts.model_admin`. A custom Compose project name belongs in that file.

**Offline GGUF import.** With the chosen Ollama service running, import a trusted, single-file GGUF whose architecture, tokenizer and chat template the runtime supports. Supply the publisher's SHA-256 obtained over an authenticated channel. The CLI streams it into a temporary directory in the container, checks the transferred bytes, creates the named model and removes temporary files. Allow enough free Docker storage for the temporary and imported copies. Import and download acquire the same exclusive lock on the weights volume and refuse an existing target tag. Assign a fresh tag to each offline revision so existing deployments can still select the previous one. Existing Ollama stores can also use the transfer procedure in [DEPLOYMENT.md](DEPLOYMENT.md).

```sh
docker compose --profile cpu up -d --pull never --wait ollama-cpu
python3 -m scripts.model_admin stage --profile cpu --model local-chat:release1 \
  --source /mnt/transfer/model.gguf --sha256 "$PUBLISHER_SHA256"
python3 -m scripts.model_admin list --profile cpu
python3 -m scripts.model_admin switch --profile cpu --model local-chat:release1
```

**Optional registry download.** Downloading requires the named tag, `--confirm-download` and the pinned Ollama image already present. Drain tasks and stop both Ollama services sharing the volume first. The transient downloader has a two-hour transfer deadline, loopback listener and outbound network. It receives the weights volume and contacts the official registry. No inference port is published. The CLI refuses a cloud tag or arbitrary registry URL. Record the resulting Ollama model ID because registry tags can be updated.

```sh
python3 -m scripts.model_admin download --profile cpu --model qwen2.5:7b --confirm-download
docker compose --profile cpu up -d --pull never --wait ollama-cpu
docker compose exec ollama-cpu ollama list
python3 -m scripts.model_admin switch --profile cpu --model qwen2.5:7b
```

## Stage and select vLLM

Transfer the model to an owner-controlled, immutable directory outside the checkout. Record the publisher, model ID, license, full upstream commit, quantization and trusted checksums for all required artifacts. Verify these checksums on the target. If using Hugging Face on a connected staging host, request the exact revision and required filenames, then materialize just the snapshot's files in a dedicated directory. The Hugging Face download cache contains links and metadata and is unsuitable for direct mounting. [Downloading a pinned revision](https://huggingface.co/docs/huggingface_hub/en/guides/download)

`stage` checks the layout and records its absolute path. The directory needs `config.json`, tokenizer configuration and tokenizer data, a chat template, and either `model.safetensors` or an index referencing all required safetensors shards. The check rejects links, unrelated files, dynamic custom-code mappings and missing shards. The runtime reads the directory through a read-only mount with Hugging Face offline mode, safetensors loading and usage telemetry disabled. Keep executable/pickle weights and private project data out of the model directory. Actual compatibility is established at load and inference on the target.

```sh
python3 -m scripts.model_admin stage --profile vllm --source /srv/relay-models/qwen-awq-release1
python3 -m scripts.model_admin switch --profile vllm --model local-qwen-awq
# After the selected profile starts and becomes healthy
python3 -m scripts.model_admin list --profile vllm
```

## Switch roles and measure concurrency

`switch` stores the default model and the **complete** set of optional role mappings, selects the local provider for all roles and clears fallback. Without `--role` every agent shares the selected model. Each named Ollama model must already appear in the selected service's inventory. vLLM serves one set of weights with the selected API name. Concurrent vLLM requests share those weights.

For example, provision both tags before selecting the GPU route below. Keep only the GPU Ollama service running for its shared store.

```sh
python3 -m scripts.model_admin switch --profile gpu --model qwen2.5:7b \
  --role software_engineer=qwen2.5-coder:7b
```

For a target that can hold both models, set `OLLAMA_MAX_LOADED_MODELS=2` in the private configuration. Set `OLLAMA_NUM_PARALLEL` for simultaneous requests **per model**. `OLLAMA_CONTEXT_LENGTH` changes per-request context and `OLLAMA_MAX_QUEUE` bounds the waiting queue at the inference server. The app's `TASK_ACTIVE` and `TASK_QUEUED` operate at the task level. Budget for both model allocations and each active context before raising limits. Insufficient memory can cause queuing, eviction, CPU offload or failure. [Ollama concurrency](https://docs.ollama.com/faq#how-does-ollama-handle-concurrent-requests)

On vLLM, tune `VLLM_MAX_MODEL_LEN`, `VLLM_MAX_NUM_SEQS` and `VLLM_GPU_MEMORY_UTILIZATION` together. `VLLM_TENSOR_PARALLEL_SIZE` reserves the same number of NVIDIA devices as tensor-parallel workers. Check that the model can partition across that count. Container CPU, RAM, PID and shared-memory quotas are listed in `.env.example`. [vLLM serving arguments](https://docs.vllm.ai/en/v0.32.0/cli/serve/) · [Docker GPU reservations](https://docs.docker.com/compose/how-tos/gpu-support/)

Apply saved settings after active tasks drain. A systemd installation uses `sudo systemctl restart relay-workbench`; its boot helper selects the stored profile and stops conflicting services. For standalone Compose, stop the previous model service and run `docker compose --profile gpu up -d --pull never --wait app ollama-gpu`, substituting the service and profile you selected. Prepare the pinned image for a newly selected profile before restarting an offline installation.

Check `docker compose ps`, run `docker compose exec -T app python -m scripts.check_server --inference` and inspect the returned model-call evidence. During concurrent work sample `docker compose exec ollama-gpu ollama ps`, `docker stats` and `nvidia-smi` on the host. Confirm that both expected models actually reside on the intended device. Record exact model IDs, image digest, driver, context, queue settings, token throughput, tail latency and per-task quality. To revert, select the previous model and role mappings, restore its capacity settings, restart and repeat the inference check. [Hardware sizing and existing measurements](HARDWARE_REQUIREMENTS.md) · [Evaluation](TESTING.md)
