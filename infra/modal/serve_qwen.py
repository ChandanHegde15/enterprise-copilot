"""Qwen3-4B behind vLLM's OpenAI-compatible server on Modal (FINAL_PLAN.md §5b step 6).

Optional: Modal requires a payment method for every GPU type (checked 2026-12-11), so the free
deployment runs without a model (LLM_ENABLED=false: answers are quoted passages). With a card,
Modal's monthly free credits cover light use.

One L4 GPU, scales to zero when idle, weights cached in a Modal Volume, every request needs
the API key from the Modal secret ``enterprise-copilot-llm`` (key ``VLLM_API_KEY``).

Deploy (from the repository root, with the backend venv that has ``modal`` installed):

    modal secret create enterprise-copilot-llm VLLM_API_KEY=<a long random string>
    modal deploy infra/modal/serve_qwen.py

Then set on Render: LLM_ENABLED=true, LLM_BASE_URL=https://<printed URL>/v1,
LLM_API_KEY=<the same string>. Stop it with ``modal app stop enterprise-copilot-llm``.
"""

from __future__ import annotations

import os
import subprocess

import modal

MODEL = "Qwen/Qwen3-4B"
# A fixed revision keeps answers reproducible; update deliberately.
MODEL_REVISION = "main"
VLLM_PORT = 8000
MINUTES = 60

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install("vllm==0.10.1.1", "huggingface_hub[hf_transfer]==0.34.4")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1", "VLLM_USE_V1": "1"})
)

# Weights and vLLM's compilation cache survive between cold starts (faster start, no re-download).
hf_cache = modal.Volume.from_name("enterprise-copilot-hf-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("enterprise-copilot-vllm-cache", create_if_missing=True)

app = modal.App("enterprise-copilot-llm")


@app.function(
    image=image,
    gpu="L4",
    secrets=[modal.Secret.from_name("enterprise-copilot-llm")],
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    scaledown_window=5 * MINUTES,  # scale to zero after 5 idle minutes (free credits)
    timeout=10 * MINUTES,
    max_containers=1,  # a single GPU at most: protects the monthly free credits
)
@modal.concurrent(max_inputs=16)
@modal.web_server(port=VLLM_PORT, startup_timeout=10 * MINUTES)
def serve() -> None:
    api_key = os.environ["VLLM_API_KEY"]
    command = [
        "vllm",
        "serve",
        MODEL,
        "--revision",
        MODEL_REVISION,
        "--served-model-name",
        MODEL,
        "--host",
        "0.0.0.0",  # noqa: S104 (inside the container; Modal's proxy is the only way in)
        "--port",
        str(VLLM_PORT),
        "--api-key",
        api_key,
        "--max-model-len",
        "8192",
        "--gpu-memory-utilization",
        "0.90",
        # Skip CUDA graph capture: a faster cold start matters more than peak speed here.
        "--enforce-eager",
    ]
    subprocess.Popen(command)  # noqa: S603 (fixed arguments)
