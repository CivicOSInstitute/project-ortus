#!/usr/bin/env python3
import argparse
import subprocess
from datetime import datetime


def run(cmd: list[str]):
    subprocess.run(cmd, check=True)


def main():
    parser = argparse.ArgumentParser(description="Commit Ortus progress with structured message")
    parser.add_argument("--day", type=int, required=True)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--summary", default="artifact progression")
    parser.add_argument("--all", action="store_true", help="git add -A before commit")
    args = parser.parse_args()

    if args.day < 1 or args.day > 14:
        raise SystemExit("--day must be between 1 and 14")

    if args.all:
        run(["git", "add", "-A"])

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    message = f"day-{args.day:02d}: {args.summary} [phase:{args.phase}] ({timestamp})"
    run(["git", "commit", "-m", message])
    print(message)


if __name__ == "__main__":
    main()
