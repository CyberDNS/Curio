#!/usr/bin/env python3
"""The README's Docker Compose install, read the way CI follows it.

    compose_install.py [--readme FILE] COMMAND ...
        Read FILE instead of the repository's README.md, e.g. the README of
        the last 1.x release for its install.

    compose_install.py check-readme
        The README shows compose.yaml unchanged; exit 1 with a diff if not.

    compose_install.py block --section HEADING --contains TEXT
        Print the code block of the README section HEADING (a part of the heading
        is enough) that contains TEXT, without its fence and indentation.

    compose_install.py env [KEY=VALUE ...]
        Print the README's .env, with KEY set to VALUE: replaced where the README
        has it, added at the end where it does not.

Only the standard library: the CI job runs it with the runner's python3.
"""

import argparse
import difflib
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
COMPOSE = ROOT / "compose.yaml"

INSTALL_SECTION = "Option 1: Docker Compose"
ENV_MARKER = "SECRET_KEY="

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FENCE = re.compile(r"^(\s*)```(\S*)\s*$")


class ReadmeError(Exception):
    pass


def section(text: str, heading: str) -> str:
    """The lines under the first heading containing `heading`, up to the next heading
    of the same or a higher level."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        match = HEADING.match(line)
        if match and heading in match.group(2):
            level = len(match.group(1))
            body = []
            in_code = False
            for following in lines[i + 1 :]:
                if FENCE.match(following):
                    in_code = not in_code
                nxt = None if in_code else HEADING.match(following)
                if nxt and len(nxt.group(1)) <= level:
                    break
                body.append(following)
            return "\n".join(body)
    raise ReadmeError(f'README has no heading with "{heading}"')


def blocks(text: str) -> list[tuple[str, str]]:
    """Every fenced code block as (language, content), dedented."""
    found = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        start = FENCE.match(lines[i])
        if not start:
            i += 1
            continue
        indent, language = start.group(1), start.group(2)
        body = []
        i += 1
        while i < len(lines) and lines[i].strip() != "```":
            body.append(
                lines[i][len(indent) :] if lines[i].startswith(indent) else lines[i]
            )
            i += 1
        found.append((language, textwrap.dedent("\n".join(body)) + "\n"))
        i += 1
    return found


def block(text: str, heading: str, contains: str, language: str | None = None) -> str:
    matches = [
        body
        for lang, body in blocks(section(text, heading))
        if contains in body and (language is None or lang == language)
    ]
    if len(matches) != 1:
        raise ReadmeError(
            f'README section "{heading}" has {len(matches)} code blocks with "{contains}", '
            "expected exactly one"
        )
    return matches[0]


def check_readme(readme: str, compose: str) -> list[str]:
    """The differences between the README's compose block and compose.yaml."""
    shown = block(readme, INSTALL_SECTION, "services:", language="yaml")
    if shown == compose:
        return []
    return list(
        difflib.unified_diff(
            compose.splitlines(),
            shown.splitlines(),
            "compose.yaml",
            "README.md",
            lineterm="",
        )
    )


def env(readme: str, overrides: dict[str, str]) -> str:
    """The README's .env with `overrides` applied."""
    lines = block(readme, INSTALL_SECTION, ENV_MARKER).splitlines()
    left = dict(overrides)
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and key in left:
            out.append(f"{key}={left.pop(key)}")
        else:
            out.append(line)
    out.extend(f"{key}={value}" for key, value in left.items())
    return "\n".join(out) + "\n"


def parse_overrides(pairs: list[str]) -> dict[str, str]:
    overrides = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise ReadmeError(f"not KEY=VALUE: {pair}")
        overrides[key] = value
    return overrides


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--readme", type=Path, default=README)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-readme")
    block_cmd = commands.add_parser("block")
    block_cmd.add_argument("--section", required=True)
    block_cmd.add_argument("--contains", required=True)
    env_cmd = commands.add_parser("env")
    env_cmd.add_argument("overrides", nargs="*", metavar="KEY=VALUE")
    args = parser.parse_args(argv)

    readme = args.readme.read_text()
    try:
        if args.command == "check-readme":
            diff = check_readme(readme, COMPOSE.read_text())
            if diff:
                print(
                    "The README does not show compose.yaml as it is:", file=sys.stderr
                )
                print("\n".join(diff), file=sys.stderr)
                return 1
            print("The README shows compose.yaml unchanged.")
        elif args.command == "block":
            sys.stdout.write(block(readme, args.section, args.contains))
        elif args.command == "env":
            sys.stdout.write(env(readme, parse_overrides(args.overrides)))
    except ReadmeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
