"""Download Roboflow Universe datasets in YOLOv8 format through Roboflow's export API.

Needs a (free) Roboflow API key: https://app.roboflow.com -> Settings -> API key.
    $env:ROBOFLOW_API_KEY = "<key>"
    python scripts/ppe_master/download_roboflow.py --out D:/datasets \
        mohamed-traore-2ekkp/ppe-detection-l80fg roboflow-universe-projects/personal-protective-equipment-combined-model

A spec is WORKSPACE/PROJECT or WORKSPACE/PROJECT/VERSION (latest version when omitted).
Prints each project's licence: check it before using the data commercially.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

API = "https://api.roboflow.com"


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def download(spec: str, out_root: Path, key: str) -> Path:
    parts = spec.strip("/").split("/")
    workspace, project = parts[0], parts[1]
    version = parts[2] if len(parts) > 2 else None
    info = _get_json(f"{API}/{workspace}/{project}?api_key={key}")
    proj = info.get("project", {})
    if version is None:
        versions = info.get("versions") or []
        if not versions:
            raise SystemExit(f"{spec}: no generated versions to export")
        version = str(versions[-1]["id"]).rsplit("/", 1)[-1]
    print(f"{spec} v{version}: {proj.get('name')} | images={proj.get('images')} | "
          f"classes={list((proj.get('classes') or {}).keys())} | licence={proj.get('license')}")
    export = _get_json(f"{API}/{workspace}/{project}/{version}/yolov8?api_key={key}")
    link = (export.get("export") or {}).get("link")
    if not link:
        raise SystemExit(f"{spec}: export not ready yet; run again in a minute ({export})")
    dest = out_root / f"{project}_v{version}"
    dest.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(link, timeout=600) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(dest)
    (dest / "SOURCE.json").write_text(json.dumps({"spec": spec, "version": version, "license": proj.get("license"),
                                                  "name": proj.get("name")}, indent=2), encoding="utf-8")
    print(f"  -> {dest}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("specs", nargs="+")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    key = os.environ.get("ROBOFLOW_API_KEY")
    if not key:
        print("Set ROBOFLOW_API_KEY first.", file=sys.stderr)
        return 2
    for spec in args.specs:
        download(spec, Path(args.out), key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
