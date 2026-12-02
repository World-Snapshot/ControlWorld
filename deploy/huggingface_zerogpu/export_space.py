#!/usr/bin/env python3
"""Export the standalone source bundle for the WSM ZeroGPU Gradio Space."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess


TEMPLATE_ROOT = Path(__file__).resolve().parent
CONTROLWORLD_ROOT = TEMPLATE_ROOT.parents[1]
DEFAULT_WSMS_ROOT = CONTROLWORLD_ROOT / "plugins" / "WSMs"
DEFAULT_WSG_READER_ROOT = DEFAULT_WSMS_ROOT / "WSM_v1" / "wsg_reader"
MODEL_SETUP = CONTROLWORLD_ROOT / "deploy" / "huggingface_space" / "start_space.py"
TEMPLATE_FILES = (
    "README.md", "requirements.txt", "app.py", "zerogpu_bridge.js", "smoke_test.py",
)


def _tracked_files(repo: Path) -> list[Path]:
    output = subprocess.check_output(["git", "-C", str(repo), "ls-files", "-z"])
    return [Path(value.decode("utf-8")) for value in output.split(b"\0") if value]


def _copy_tracked(
    repo: Path,
    destination: Path,
    *,
    excluded_prefixes: tuple[str, ...] = (),
) -> int:
    copied = 0
    for relative in _tracked_files(repo):
        posix = relative.as_posix()
        if relative.suffix == ".pyc" or "__pycache__" in relative.parts:
            continue
        if posix == ".gitmodules" or any(
            posix == prefix or posix.startswith(prefix + "/")
            for prefix in excluded_prefixes
        ):
            continue
        source = repo / relative
        if not source.is_file() and not source.is_symlink():
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            resolved = source.resolve()
            if not resolved.is_file():
                continue
            shutil.copy2(resolved, target)
        else:
            shutil.copy2(source, target)
        copied += 1
    return copied


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wsms-root", type=Path, default=DEFAULT_WSMS_ROOT)
    parser.add_argument("--wsg-reader-root", type=Path, default=None)
    args = parser.parse_args()

    destination = args.output.expanduser().resolve()
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"Output directory is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    wsms_root = args.wsms_root.expanduser().resolve()
    reader_root = (
        args.wsg_reader_root.expanduser().resolve()
        if args.wsg_reader_root is not None
        else DEFAULT_WSG_READER_ROOT.resolve()
    )

    wsms_destination = destination / "plugins" / "WSMs"
    wsms_count = _copy_tracked(
        wsms_root,
        wsms_destination,
        excluded_prefixes=(
            "assets", "src/examples", "src/tests", "WSM_v1/debug", "WSM_v1/env",
            "WSM_v1/manual_processing", "WSM_v1/paper", "WSM_v1/wsg_reader",
        ),
    )
    reader_count = _copy_tracked(
        reader_root,
        wsms_destination / "WSM_v1" / "wsg_reader",
    )
    (destination / "plugins").mkdir(parents=True, exist_ok=True)
    shutil.copy2(CONTROLWORLD_ROOT / "plugins" / "plugin_base.py", destination / "plugins" / "plugin_base.py")
    # WSM's browser module imports this path relative to
    # plugins/WSMs/WSM_v1/webui/index.js.  ControlWorld normally resolves it
    # through its plugin server; the standalone Gradio bundle provides the
    # same module at the literal browser-relative location.
    shutil.copy2(
        CONTROLWORLD_ROOT / "plugins" / "plugin-loader.js",
        destination / "plugins" / "WSMs" / "plugin-loader.js",
    )
    for filename in TEMPLATE_FILES:
        shutil.copy2(TEMPLATE_ROOT / filename, destination / filename)
    shutil.copy2(MODEL_SETUP, destination / "model_setup.py")

    print(f"ZeroGPU Space bundle: {destination}")
    print(f"WSMs tracked files: {wsms_count}")
    print(f"WSG Reader tracked files: {reader_count}")
    print("Training logs, local weights, caches, outputs, environments, debug, and Git metadata: excluded")


if __name__ == "__main__":
    main()
