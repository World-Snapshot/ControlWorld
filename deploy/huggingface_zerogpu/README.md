---
title: WSM ZeroGPU
emoji: 🌐
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
python_version: 3.12
fullWidth: true
header: mini
pinned: false
models:
  - World-Snapshot/WSM_v1
---

# WSM ZeroGPU

This Gradio Space preserves the WSM ControlWorld inference workflow while using
Hugging Face ZeroGPU for per-request GPU allocation. It shares the released
task catalog, locked paper demonstrations, input validation, monolithic WSM
container, and inference implementation with the full ControlWorld deployment.

The complete FastAPI/WebSocket/Viser interface remains available in the Docker
deployment. This Space is the queue-friendly Gradio entry for public inference.

## Runtime variables

| Variable | Default | Purpose |
|---|---|---|
| `WSM_SPACE_MODEL_REPO` | `World-Snapshot/WSM_v1` | Released monolithic WSM repository |
| `WSM_SPACE_PROFILE` | `paper-demo` | TunnelingNets materialized for the public interface |
| `WSM_ZERO_GPU_SIZE` | `large` | ZeroGPU allocation: `large` (48 GB) or `xlarge` (96 GB) |
| `WSM_MODEL_CACHE` | Hugging Face cache sibling | Materialized byte ranges from `WSM_v1.wsm` |

An optional read-only `HF_TOKEN` Space secret can raise Hub download limits.
Never commit a token to the repository.

## Export

```bash
python deploy/huggingface_zerogpu/export_space.py \
  --output /tmp/wsm-zerogpu-space
```

For a source-only structural check that does not download model weights:

```bash
cd /tmp/wsm-zerogpu-space
WSM_ZERO_GPU_SKIP_DOWNLOAD=1 python app.py --check
```

