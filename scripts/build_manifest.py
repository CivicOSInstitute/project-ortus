#!/usr/bin/env python3
# Copyright 2026 Ortus contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--checksums", required=True)
    ap.add_argument("--run-id", default=f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    args = ap.parse_args()

    root = Path(args.root)
    excluded = {Path(args.out).name, Path(args.checksums).name}
    files = [p for p in root.rglob("*") if p.is_file() and p.name not in excluded]
    files.sort()

    entries = []
    for p in files:
        digest = sha256_file(p)
        entries.append(
            {"path": str(p.relative_to(root)), "sha256": digest, "bytes": p.stat().st_size}
        )

    manifest = {
        "run_id": args.run_id,
        "generated_at_utc": iso_now(),
        "root": str(root),
        "file_count": len(entries),
        "files": entries,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    checksum_path = Path(args.checksums)
    with checksum_path.open("w", encoding="utf-8") as f:
        for e in entries:
            f.write(f"{e['sha256']}  {e['path']}\n")


if __name__ == "__main__":
    main()
