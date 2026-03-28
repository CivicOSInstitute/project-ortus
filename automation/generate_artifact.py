#!/usr/bin/env python3
import argparse
from datetime import datetime, timezone
from pathlib import Path

PHASE_BY_DAY = {
    1: "foundations", 2: "foundations", 3: "foundations",
    4: "architecture", 5: "architecture", 6: "architecture",
    7: "implementation", 8: "implementation", 9: "implementation",
    10: "validation", 11: "validation", 12: "validation",
    13: "integration", 14: "integration",
}


def build_markdown(day: int, name: str, phase: str) -> str:
    ts = datetime.now(timezone.utc).isoformat()
    return f"""# Day {day} Artifact: {name}\n\n## Metadata\n- Day: {day}\n- Phase: {phase}\n- Status: planned\n- Created: {ts}\n\n## Objective\nDescribe the intended output and why it matters.\n\n## Deliverable\nDocument the produced artifact content here.\n\n## Definition of Done\n- [ ] Matches roadmap objective\n- [ ] Validated for quality/security\n- [ ] Ready for commit\n"""


def build_json(day: int, name: str, phase: str) -> str:
    ts = datetime.now(timezone.utc).isoformat()
    return "{" + f'''\n  "day": {day},\n  "name": "{name}",\n  "phase": "{phase}",\n  "status": "planned",\n  "owner": "unassigned",\n  "created_at": "{ts}",\n  "updated_at": "{ts}",\n  "notes": "",\n  "dependencies": []\n''' + "}\n"


def main():
    parser = argparse.ArgumentParser(description="Generate Project Ortus artifact stubs")
    parser.add_argument("--day", type=int, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--type", choices=["md", "json"], default="md")
    parser.add_argument("--out", default="artifacts")
    args = parser.parse_args()

    if args.day < 1 or args.day > 14:
        raise SystemExit("--day must be between 1 and 14")

    phase = PHASE_BY_DAY[args.day]
    ext = args.type
    safe_name = args.name.strip().lower().replace(" ", "-")
    out_dir = Path(args.out) / f"day-{args.day:02d}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{safe_name}.{ext}"

    content = build_markdown(args.day, args.name, phase) if ext == "md" else build_json(args.day, args.name, phase)
    out_file.write_text(content, encoding="utf-8")
    print(f"Created {out_file}")


if __name__ == "__main__":
    main()
