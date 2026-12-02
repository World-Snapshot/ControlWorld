#!/usr/bin/env python3
"""Run a real Paper Demo request against a WSM ZeroGPU-compatible server."""

from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path

from gradio_client import Client


def data_url(path: Path) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:application/octet-stream;base64,{encoded}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8891")
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--task-id", default="dense:Channel_Head_000001")
    parser.add_argument("--catalog-only", action="store_true")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument(
        "--custom-input",
        action="store_true",
        help="Submit the fixture through the ordinary upload path outside Paper Demo.",
    )
    args = parser.parse_args()

    # Catalog JSON contains server-side checkpoint paths. They are ordinary
    # protocol strings, not Gradio file outputs for the client to download.
    client = Client(args.url, verbose=False, download_files=False)
    catalog = client.predict(
        {"action": "get_catalog", "data": {}}, api_name="/wsm_cpu"
    )
    manifest_path = (
        args.bundle
        / "plugins/WSMs/WSM_v1/webui/demo_assets/manifest.json"
    )
    records = json.loads(manifest_path.read_text(encoding="utf-8"))["records"]
    paper_heads = {
        f"{record.get('source') or 'dense'}:Channel_Head_{int(record['head_index']):06d}"
        for record in records
    }
    tasks = {item["id"]: item for item in catalog["tasks"]}
    unavailable = [
        head for head in sorted(paper_heads)
        if not tasks.get(head, {}).get("supported")
    ]
    print(
        f"paper_records={len(records)} paper_heads={len(paper_heads)} "
        f"supported={len(paper_heads) - len(unavailable)}"
    )
    if unavailable:
        raise RuntimeError("Unavailable Paper Demo Heads: " + ", ".join(unavailable))
    if args.catalog_only:
        return

    task = tasks[args.task_id]
    if not task.get("supported"):
        raise RuntimeError(task.get("unsupported_reason") or f"{args.task_id} is unavailable")
    record = next(item for item in records if item["task_id"] == args.task_id)

    request_inputs = []
    for item in record["inputs"]:
        input_path = manifest_path.parent / item["raw_asset"]
        encoded = data_url(input_path)
        validation = client.predict(
            {
                "action": "validate_input",
                "data": {
                    "task_id": task["id"],
                    "checkpoint": task["default_checkpoint"],
                    "token": item["token"],
                    "data_url": encoded,
                    "filename": input_path.name,
                    "generate_preview": False,
                    "paper_demo": not args.custom_input,
                    "latent_asset": "",
                    "self_preprocess": False,
                },
            },
            api_name="/wsm_cpu",
        )
        if validation.get("runnable") is False:
            raise RuntimeError(f"Input validation failed: {validation}")
        request_inputs.append(
            {
                "token": item["token"],
                "data_url": encoded,
                "filename": input_path.name,
                "latent_asset": "",
                "self_preprocess": False,
            }
        )

    request = {
        "task_id": task["id"],
        "composite": False,
        "checkpoint": task["default_checkpoint"],
        "inputs": request_inputs,
        "prompt": record.get("prompt", ""),
        "exact_prompt_only": bool(record.get("exact_prompt_only", False)),
        "paper_demo": not args.custom_input,
        "paper_demo_id": record["id"] if not args.custom_input else "",
        "paper_output_view": record.get("paper_output_view", "native"),
        "steps": int(record.get("steps", 10)),
        "size": int(record.get("size", 480)),
        "seed": int(record.get("seed", 20260813)),
    }
    snapshots = list(client.submit(request, api_name="/wsm_inference"))
    if not snapshots or snapshots[-1].get("status") != "completed":
        raise RuntimeError(f"Inference did not complete: {snapshots[-1] if snapshots else 'no response'}")
    final = snapshots[-1]
    outputs = final.get("outputs") or []
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        for index, output in enumerate(outputs):
            match = re.fullmatch(r"data:([^;]+);base64,(.*)", str(output.get("image") or ""), re.DOTALL)
            if match is None:
                continue
            filename = str(output.get("filename") or f"output_{index:02d}.png")
            target = args.output_dir / f"{index:02d}_{filename}"
            target.write_bytes(base64.b64decode(match.group(2)))
        (args.output_dir / "response.json").write_text(
            json.dumps(
                [{key: value for key, value in output.items() if key != "image"} for output in outputs],
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
    print(
        f"status={final['status']} task={final.get('task', {}).get('id')} "
        f"outputs={len(outputs)} log_lines={len(str(final.get('log', '')).splitlines())}"
    )


if __name__ == "__main__":
    main()
