#!/usr/bin/env python3
"""Pack / unpack the model weights as one verified archive (standard library only).

The weights are not in git (large binaries). Build the bundle once where the models already are, then install it on
any new machine, from a file, a share or a URL you control:

    python scripts/models_bundle.py pack   models-bundle.tar.gz          # on the machine that has ./models
    python scripts/models_bundle.py unpack models-bundle.tar.gz          # on the new machine (verifies every file)
    python scripts/models_bundle.py unpack https://files.example.org/models-bundle.tar.gz

Only files listed in deploy/models.sha256 are packed or extracted, and every extracted file is checked against its
SHA-256, so a wrong or tampered archive is rejected. Licences: see models/README.md (ship the licence files with
the weights).
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preflight import FAIL, ROOT, parse_manifest, sha256_file, verify_models  # noqa: E402

MANIFEST = ROOT / "deploy" / "models.sha256"
EXTRA_DOCS = ("models/README.md",)  # licence/provenance notes travel with the weights


def pack(archive: Path, root: Path = ROOT, manifest: Path = MANIFEST) -> int:
    rows = parse_manifest(manifest)
    present = [r for r in rows if (root / r[2]).is_file()]
    results = verify_models(root, present)
    bad = [m for lvl, m in results if lvl == FAIL]
    if bad:
        print("refusing to pack: " + "; ".join(bad))
        return 1
    missing_required = [r[2] for r in rows if r[3] == "required" and r not in present]
    if missing_required:
        print("refusing to pack: required model files are missing: " + ", ".join(missing_required))
        return 1
    with tarfile.open(archive, "w:gz") as tar:
        for _, _, rel, _ in present:
            tar.add(root / rel, arcname=rel)
        for rel in EXTRA_DOCS:
            if (root / rel).is_file():
                tar.add(root / rel, arcname=rel)
    skipped = len(rows) - len(present)
    print(f"packed {len(present)} files into {archive} ({archive.stat().st_size / 1e6:.0f} MB)"
          + (f"; {skipped} optional file(s) not present on this machine were left out" if skipped else ""))
    return 0


def unpack(source: str, root: Path = ROOT, manifest: Path = MANIFEST) -> int:
    rows = parse_manifest(manifest)
    allowed = {r[2] for r in rows} | set(EXTRA_DOCS)
    tmp_dir = Path(tempfile.mkdtemp(prefix="models-bundle-"))
    try:
        if source.startswith(("http://", "https://")):
            archive = tmp_dir / "bundle.tar.gz"
            print(f"downloading {source} ...")
            with urllib.request.urlopen(source, timeout=60) as resp, archive.open("wb") as out:  # noqa: S310 - user-supplied URL
                shutil.copyfileobj(resp, out)
        else:
            archive = Path(source)
        staging = tmp_dir / "x"
        staging.mkdir()
        with tarfile.open(archive, "r:*") as tar:
            for member in tar.getmembers():
                # Plain files named exactly in the manifest only: no links, no absolute or '..' paths.
                if not member.isfile() or member.name not in allowed:
                    print(f"ignoring unexpected archive entry {member.name!r}")
                    continue
                target = staging / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, target.open("wb") as dst:  # type: ignore[union-attr]
                    shutil.copyfileobj(src, dst)
        results = verify_models(staging, [r for r in rows if (staging / r[2]).is_file()])
        bad = [m for lvl, m in results if lvl == FAIL]
        if bad:
            print("archive rejected, nothing installed: " + "; ".join(bad))
            return 1
        installed: List[str] = []
        for _, _, rel, _ in rows:
            if (staging / rel).is_file():
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(staging / rel, dest)
                installed.append(rel)
        for rel in EXTRA_DOCS:
            if (staging / rel).is_file() and not (root / rel).exists():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(staging / rel, root / rel)
        print(f"installed {len(installed)} verified model files into {root / 'models'}")
        still_missing = [r[2] for r in rows if r[3] == "required" and not (root / r[2]).is_file()]
        if still_missing:
            print("WARNING: still missing required files: " + ", ".join(still_missing))
            return 1
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="create a bundle from ./models")
    p.add_argument("archive")
    u = sub.add_parser("unpack", help="verify and install a bundle (file path or http(s) URL)")
    u.add_argument("source")
    args = ap.parse_args(argv)
    return pack(Path(args.archive)) if args.cmd == "pack" else unpack(args.source)


if __name__ == "__main__":
    sys.exit(main())
