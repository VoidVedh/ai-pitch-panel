"""Download local MediaPipe FaceLandmarker assets (Apache 2.0) into data/mediapipe/ for 100% offline/local privacy."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DEST = Path(os.getenv("MEDIAPIPE_DIR", str(ROOT / "data" / "mediapipe")))
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"


def fetch_mediapipe(dest: Path = DEST) -> None:
    (dest / "wasm").mkdir(parents=True, exist_ok=True)
    bundle = dest / "vision_bundle.mjs"
    if not bundle.is_file():
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["npm", "pack", "@mediapipe/tasks-vision"], cwd=td, check=True, capture_output=True)
            tgz = next(Path(td).glob("*.tgz"))
            subprocess.run(["tar", "-xzf", str(tgz), "-C", td], check=True)
            pkg = Path(td) / "package"
            shutil.copy(pkg / "vision_bundle.mjs", bundle)
            for wf in (pkg / "wasm").glob("*"):
                shutil.copy(wf, dest / "wasm" / wf.name)

    model_dest = dest / "face_landmarker.task"
    if not model_dest.is_file():
        with httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=90.0) as r:
            r.raise_for_status()
            tmp = model_dest.with_suffix(".part")
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    f.write(chunk)
            tmp.replace(model_dest)

    print("Local MediaPipe assets ready:")
    for p in sorted(dest.rglob("*")):
        if p.is_file():
            try:
                label = p.relative_to(ROOT)
            except ValueError:
                label = p
            print(f"  {label} ({p.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    fetch_mediapipe()
