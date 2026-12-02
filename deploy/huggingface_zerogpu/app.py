#!/usr/bin/env python3
"""Queue-friendly Gradio interface for WSM inference on ZeroGPU."""

from __future__ import annotations

# ZeroGPU must patch CUDA before torch or a torch-dependent WSM module imports.
try:
    import spaces  # type: ignore
except ImportError:  # Local structural tests use a no-op compatibility decorator.
    class _LocalSpaces:
        @staticmethod
        def GPU(*decorator_args, **decorator_kwargs):
            def decorate(function):
                return function
            if decorator_args and callable(decorator_args[0]):
                return decorator_args[0]
            return decorate

    spaces = _LocalSpaces()

import argparse
from collections import deque
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
import uuid

import gradio as gr
import numpy as np


SPACE_ROOT = Path(__file__).resolve().parent
WSM_PLUGIN_ROOT = SPACE_ROOT / "plugins" / "WSMs"
WSM_ROOT = WSM_PLUGIN_ROOT / "WSM_v1"
WEBUI_ROOT = WSM_ROOT / "webui"
DEMO_ROOT = WEBUI_ROOT / "demo_assets"
DEMO_MANIFEST = DEMO_ROOT / "manifest.json"
MODEL_REPO = os.getenv("WSM_SPACE_MODEL_REPO", "World-Snapshot/WSM_v1")
GPU_SIZE = os.getenv("WSM_ZERO_GPU_SIZE", "large").strip().lower()
if GPU_SIZE not in {"large", "xlarge"}:
    raise ValueError("WSM_ZERO_GPU_SIZE must be 'large' or 'xlarge'")

for candidate in (SPACE_ROOT / "plugins", WSM_PLUGIN_ROOT, WSM_ROOT):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

cache_home = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface"))
os.environ.setdefault("WSM_MODEL_CACHE", str(cache_home.parent / "wsm_model_cache"))
os.environ.setdefault("WSM_MODEL_SOURCE", MODEL_REPO)
os.environ.setdefault("WSM_SPACE_PROFILE", "paper-demo")


def _truthy(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"", "0", "false", "no", "off"}


def _json_safe(value: Any) -> Any:
    """Normalize backend protocol values for Gradio's strict JSON encoder."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, deque)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    return value


STARTUP_ERROR = ""
MODEL_SUMMARY: dict[str, Any] = {}
if not _truthy("WSM_ZERO_GPU_SKIP_DOWNLOAD"):
    try:
        from model_setup import prepare_models

        MODEL_SUMMARY = prepare_models()
    except Exception as exc:  # Keep the UI reachable and report a precise error.
        STARTUP_ERROR = f"{type(exc).__name__}: {exc}"

from webui.catalog import build_catalog
from webui.viser_backend import PluginBackend


class _Server:
    server = None


class _LogSink(io.TextIOBase):
    def __init__(self, backend: "DirectInferenceBackend", job_id: str):
        self.backend = backend
        self.job_id = job_id
        self.pending = ""

    def write(self, value: str) -> int:
        self.pending += str(value)
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if line.strip():
                self.backend._append_job_log(self.job_id, line)
        return len(value)

    def flush(self) -> None:
        if self.pending.strip():
            self.backend._append_job_log(self.job_id, self.pending)
        self.pending = ""


class DirectInferenceBackend(PluginBackend):
    """Reuse ControlWorld validation while executing inside the ZeroGPU worker."""

    def _execute_worker(
        self,
        job_id: str,
        request: dict[str, Any],
        output_path: Path,
        stage_label: str,
    ) -> None:
        if request.get("worker") == "sparse_adapter":
            raise ValueError("The ZeroGPU public profile currently exposes Dense and Custom TunnelingNets")
        from scripts.infer_TunnelingNet_Flux2_4B_wsg import run_inference

        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._append_job_log(job_id, f"[ControlWorld] {stage_label} in the ZeroGPU worker")
        self._update_job(job_id, status="running")
        sink = _LogSink(self, job_id)
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            run_inference(request, output_path)
        sink.flush()
        if not output_path.is_file():
            raise RuntimeError(f"{stage_label} produced no output image")


CATALOG: dict[str, Any] | None = None
if not STARTUP_ERROR and not _truthy("WSM_ZERO_GPU_SKIP_DOWNLOAD"):
    CATALOG = build_catalog()

_WORKER_BACKEND: DirectInferenceBackend | None = None


def _worker_backend() -> DirectInferenceBackend:
    """Create locks and runtime state inside the allocated ZeroGPU process."""
    global _WORKER_BACKEND
    if _WORKER_BACKEND is None:
        _WORKER_BACKEND = DirectInferenceBackend(_Server())
        if CATALOG is not None:
            _WORKER_BACKEND._catalog = CATALOG
    return _WORKER_BACKEND

DEMO_RECORDS = list(json.loads(DEMO_MANIFEST.read_text(encoding="utf-8")).get("records", []))

_CPU_BACKEND: DirectInferenceBackend | None = None


def _cpu_backend() -> DirectInferenceBackend:
    global _CPU_BACKEND
    if _CPU_BACKEND is None:
        _CPU_BACKEND = DirectInferenceBackend(_Server())
        if CATALOG is not None:
            _CPU_BACKEND._catalog = CATALOG
    return _CPU_BACKEND


def cpu_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Serve the exact catalog and validation actions used by ControlWorld."""
    if not isinstance(payload, dict):
        return {"error": "Malformed WSM request"}
    if STARTUP_ERROR:
        return {"error": f"Model preparation failed: {STARTUP_ERROR}"}
    if payload.get("action") not in {"get_catalog", "validate_input"}:
        return {"error": f"Unsupported CPU action: {payload.get('action')}"}
    response = _cpu_backend().handle_message(payload)
    return _json_safe(response or {"error": "The WSM backend returned no response"})


def estimate_request_duration(request: dict[str, Any]) -> int:
    steps = int((request or {}).get("steps", 10))
    composite = bool((request or {}).get("composite", False))
    # Anonymous ZeroGPU visitors are limited to a 120-second request.  Keep the
    # public demo inside that limit; the local 10-step runs complete in 52-79s.
    return min(120, 100 + steps * 8 + (80 if composite else 0))


def _create_synchronous_job(
    backend: DirectInferenceBackend,
    request: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Create an original-protocol job without leaving the ZeroGPU call thread."""
    if not backend._inference_lock.acquire(blocking=False):
        raise RuntimeError("Another WSM inference request is already running")
    backend._prune_finished_jobs()
    job_id = uuid.uuid4().hex
    now = time.time()
    with backend._jobs_lock:
        backend._jobs[job_id] = {
            "status": "queued",
            "logs": deque(
                ["[ControlWorld] WSM inference job queued in the ZeroGPU worker"],
                maxlen=600,
            ),
            "created_at": now,
            "updated_at": now,
            "error": "",
            "result": None,
        }
    return job_id, backend._job_snapshot(job_id)


@spaces.GPU(duration=estimate_request_duration, size=GPU_SIZE)
def stream_inference(request: dict[str, Any]):
    """Keep the browser job contract while executing in the allocated GPU call."""
    if STARTUP_ERROR:
        yield {"status": "failed", "error_message": STARTUP_ERROR, "log": STARTUP_ERROR}
        return
    backend = _worker_backend()
    job_id = ""
    try:
        job_id, started = _create_synchronous_job(backend, dict(request or {}))
        yield _json_safe(started)
        # PluginBackend's normal entry point starts a background thread.  CUDA
        # work must instead remain in this @spaces.GPU call so the ZeroGPU
        # allocation is active for model loading and denoising.
        backend._run_inference_job(job_id, dict(request or {}))
        yield _json_safe(backend.handle_get_inference_status({"job_id": job_id}))
    except Exception as exc:
        if job_id:
            try:
                snapshot = backend.handle_get_inference_status({"job_id": job_id})
                snapshot.setdefault("error_message", f"{type(exc).__name__}: {exc}")
                yield _json_safe(snapshot)
                return
            except Exception:
                pass
        yield {
            "status": "failed",
            "error_message": f"{type(exc).__name__}: {exc}",
            "log": f"[ZeroGPU] ERROR: {type(exc).__name__}: {exc}",
        }


CSS = """
html, body {
  width: 100% !important;
  height: 100% !important;
  min-height: 100% !important;
  margin: 0 !important;
  overflow: hidden !important;
}
.gradio-container,
.gradio-container > .main,
.gradio-container .contain,
.gradio-container .app,
.gradio-container .wrap,
.gradio-container .block,
.gradio-container .form {
  width: 100% !important;
  max-width: none !important;
  margin-left: 0 !important;
  margin-right: 0 !important;
}
.gradio-container {
  height: 100vh !important;
  height: 100dvh !important;
  min-height: 0 !important;
  padding: 0 !important;
  overflow: hidden !important;
}
#wsm-zero-nav {
  align-items: center; background: #fff; border-bottom: 1px solid #a2a9b1;
  box-shadow: 0 2px 4px rgba(0,0,0,.1); display: flex; justify-content: space-between;
  min-height: 60px; padding: 12px 30px; position: relative; z-index: 1000;
}
#wsm-zero-nav strong { color: #202122; font-size: 21px; font-weight: 500; }
#wsm-zero-nav nav { display: flex; flex-wrap: wrap; gap: 26px; }
#wsm-zero-nav a { color: #36c; font-size: 14px; text-decoration: none; }
#wsm-zero-nav a:hover { text-decoration: underline; }
body[data-theme="dark"] #wsm-zero-nav { background: #111820; border-color: #394653; }
body[data-theme="dark"] #wsm-zero-nav strong { color: #eef3f8; }
body[data-theme="dark"] #wsm-zero-nav a { color: #8bb7ff; }
#wsm-standalone-root {
  width: 100% !important;
  max-width: none !important;
  height: calc(100vh - 122px) !important;
  height: calc(100dvh - 122px) !important;
  min-height: 0 !important;
  overflow-x: hidden !important;
  overflow-y: scroll !important;
  overscroll-behavior-y: contain;
  scrollbar-gutter: stable;
  -webkit-overflow-scrolling: touch;
}
footer { display:none !important; }
"""


ASSET_REVISION = "20261201-explicit-demo-assets-v8"
PLUGIN_MODULE_URL = (
    f"/gradio_api/file={WEBUI_ROOT / 'index.js'}?v={ASSET_REVISION}"
)
BRIDGE_MODULE_URL = (
    f"/gradio_api/file={SPACE_ROOT / 'zerogpu_bridge.js'}?v={ASSET_REVISION}"
)
DEMO_MANIFEST_URL = f"/gradio_api/file={DEMO_MANIFEST}"
DEMO_ASSET_ROOT_URL = f"/gradio_api/file={DEMO_ROOT}/"
PAGE_JS = f"""() => {{
    window.__WSM_PLUGIN_MODULE_URL__ = {json.dumps(PLUGIN_MODULE_URL)};
    window.__WSM_DEMO_MANIFEST_URL__ = {json.dumps(DEMO_MANIFEST_URL)};
    window.__WSM_DEMO_ASSET_ROOT_URL__ = {json.dumps(DEMO_ASSET_ROOT_URL)};
    return import({json.dumps(BRIDGE_MODULE_URL)}).then(module => module.mount());
}}"""


def build_demo() -> gr.Blocks:
    with gr.Blocks(
        css=CSS,
        title="WSM V1 — Augustus",
        js=PAGE_JS,
        fill_width=True,
    ) as demo:
        gr.HTML("""
        <header id="wsm-zero-nav">
          <strong>ControlWorld</strong>
          <nav aria-label="ControlWorld navigation">
            <a href="https://world-snapshot.github.io/doc" target="_blank" rel="noopener noreferrer">[Document]</a>
            <a href="https://github.com/World-Snapshot/ControlWorld" target="_blank" rel="noopener noreferrer">[GitHub]</a>
            <a href="https://x.com/SenFang01" target="_blank" rel="noopener noreferrer">[Author X]</a>
          </nav>
        </header>
        """)
        gr.HTML("<div id='wsm-standalone-root'></div>")
        request = gr.JSON(visible=False)
        response = gr.JSON(visible=False)
        cpu_button = gr.Button("CPU bridge", visible=False)
        gpu_button = gr.Button("GPU bridge", visible=False)
        cpu_button.click(cpu_request, request, response, api_name="wsm_cpu")
        gpu_button.click(stream_inference, request, response, api_name="wsm_inference")
    return demo


try:
    gr.set_static_paths(paths=[SPACE_ROOT, SPACE_ROOT / "plugins", WEBUI_ROOT, DEMO_ROOT])
except AttributeError:
    pass


DEMO = build_demo()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        print(json.dumps({
            "records": len(DEMO_RECORDS),
            "model_repo": MODEL_REPO,
            "gpu_size": GPU_SIZE,
            "download_skipped": _truthy("WSM_ZERO_GPU_SKIP_DOWNLOAD"),
            "startup_error": STARTUP_ERROR,
        }, sort_keys=True))
        return
    DEMO.queue(default_concurrency_limit=1, max_size=16).launch(
        allowed_paths=[str(SPACE_ROOT), str(SPACE_ROOT / "plugins"), str(DEMO_ROOT)],
    )


if __name__ == "__main__":
    main()
