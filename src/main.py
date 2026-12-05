"""Command-line entry point for the presentation parser."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from src.parser import parse_presentation


def save_json(output, presentation):
    result = json.dumps(presentation, ensure_ascii=False, indent=2)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(result + "\n")
        temporary_path.replace(output)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Extract slides from a presentation.")
    commands = parser.add_subparsers(dest="command", required=True)
    parse = commands.add_parser("parse", help="Save a public presentation as JSON.")
    parse.add_argument("--url", required=True)
    parse.add_argument("--output", type=Path, default=Path("presentation.json"))
    args = parser.parse_args()

    try:
        presentation = parse_presentation(args.url)
        save_json(args.output, presentation)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"Saved {len(presentation['slides'])} slides to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
