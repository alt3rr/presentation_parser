"""Command-line entry point for the presentation parser."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from src.catalog import index_catalog, index_url
from src.export import to_markdown
from src.parser import parse_presentation
from src.search import search_presentations
from src.topic import parse_topic


def save_report(output, report, output_format):
    result = (
        to_markdown(report) if output_format == "markdown"
        else json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(result)
        temporary_path.replace(output)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Extract slides from a presentation.")
    commands = parser.add_subparsers(dest="command", required=True)
    parse = commands.add_parser("parse", help="Save a public presentation.")
    parse.add_argument("--url", required=True)
    parse.add_argument("--output", type=Path)
    search = commands.add_parser("search", help="Find presentations by topic.")
    search.add_argument("topic")
    search.add_argument("--limit", type=int, default=5)
    index = commands.add_parser("index", help="Collect presentations into the local index.")
    index.add_argument("--limit", type=int, default=10)
    source = index.add_mutually_exclusive_group()
    source.add_argument("--topic", help="Collect presentations from Speaker Deck search results.")
    source.add_argument("--url", help="Add one supported presentation to the local index.")
    topic = commands.add_parser("parse-topic", help="Find and parse presentations by topic.")
    topic.add_argument("topic")
    topic.add_argument("--limit", type=int, default=5)
    topic.add_argument("--output", type=Path)
    for command in (parse, topic):
        command.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args()

    try:
        if args.command == "index":
            report = index_url(args.url) if args.url else index_catalog(args.limit, args.topic)
            report.pop("discovered", None)
            print(json.dumps(report, indent=2))
            return int(bool(report["errors"] or report.get("warning")))
        if args.command == "search":
            results = search_presentations(args.topic, args.limit)
            print(json.dumps(results, indent=2))
            return 0
        if args.command == "parse-topic":
            report = parse_topic(args.topic, args.limit)
            extension = "md" if args.format == "markdown" else "json"
            output = args.output or Path(f"topic-results.{extension}")
            save_report(output, report, args.format)
            results = report["results"]
            parsed = sum("presentation" in result for result in results)
            print(f"Parsed {parsed} of {len(results)} presentations. Report: {output}")
            if report.get("warning"):
                print(report["warning"], file=sys.stderr)
            return int(parsed < len(results) or bool(report.get("warning")))
        presentation = parse_presentation(args.url)
        extension = "md" if args.format == "markdown" else "json"
        output = args.output or Path(f"presentation.{extension}")
        save_report(output, presentation, args.format)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"Saved {len(presentation['slides'])} slides to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
