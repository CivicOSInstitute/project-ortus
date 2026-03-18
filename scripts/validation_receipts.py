#!/usr/bin/env python3
import argparse, hashlib, json
from datetime import datetime, timezone

def iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default=f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    assets = [
        "governance/governance_packet.json",
        "grading/grading_summary.json",
        "simulation/simulation_traces.json"
    ]

    receipts = []
    for i, asset in enumerate(assets, start=1):
        receipts.append({
            "receipt_id": f"vr-{i:04d}",
            "asset": asset,
            "validator": "ortus-validator@2.3.0",
            "result": "pass",
            "checksum_sha256": sha256_text(f"{args.run_id}:{asset}"),
            "notes": "Sanitized example receipt"
        })

    payload = {"run_id": args.run_id, "generated_at_utc": iso_now(), "receipts": receipts}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

if __name__ == "__main__":
    main()
