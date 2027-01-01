#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard"]
#
# [tool.uv.sources]
# qaboard = { path = "../..", editable = true }
# ///
"""
The commands of `qa` and their options, from their code, for the docs: website/reference/qa-cli.json, that
<CliReference /> shows (website/plugins/reference). The website is built without Python: the file is committed.

  uv run tests/scripts/cli_reference.py           # after a change to a command, an option or its help
  uv run tests/scripts/cli_reference.py --check   # is it up to date? (tests/test_cli_reference.py, in CI)
"""
import argparse
import inspect
import json
import os
import sys
from pathlib import Path

import click

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / "website" / "reference" / "qa-cli.json"


def text_of(help: str | None) -> str | None:
  """A help text as --help shows it: without what follows \\f, which is for the code's readers."""
  return inspect.cleandoc(help).split("\f")[0].strip() if help else None


def type_of(param: click.Parameter) -> str | None:
  """What the option takes. None for flags."""
  if isinstance(param, click.Option) and (param.is_flag or param.count):
    return None
  if isinstance(param.type, click.Choice):
    return " | ".join(str(getattr(choice, "value", choice)) for choice in param.type.choices)
  return param.type.name


def default_of(param: click.Parameter) -> str | None:
  # computed ones depend on the computer, those of flags are the flag itself
  default = param.default
  if type(default) not in (str, int, float) or default == "" or (isinstance(param, click.Option) and (param.is_flag or param.count)):
    return None
  return str(default)


def param_of(param: click.Parameter) -> dict:
  described = {
    "names": [*param.opts, *param.secondary_opts] if isinstance(param, click.Option) else [param.make_metavar(click.Context(click.Command("qa")))],
    "type": type_of(param),
    "help": text_of(getattr(param, "help", None)),
    "default": default_of(param),
    "required": param.required,
    "multiple": param.multiple if isinstance(param, click.Option) else param.nargs == -1,
    "env": param.envvar if isinstance(param.envvar, str) else None,
  }
  return {key: value for key, value in described.items() if value}


def command_of(name: str, command: click.Command) -> dict:
  params = [p for p in command.params if not getattr(p, "hidden", False)]
  described = {
    "name": name,
    "help": text_of(command.help),
    "arguments": [param_of(p) for p in params if isinstance(p, click.Argument)],
    "options": [param_of(p) for p in params if isinstance(p, click.Option)],
    "extra_arguments": bool(command.context_settings.get("ignore_unknown_options")),
    "deprecated": bool(command.deprecated),
  }
  if isinstance(command, click.Group):
    described["commands"] = [command_of(f"{name} {sub}", c) for sub in sorted(command.commands) if not (c := command.commands[sub]).hidden]
  return {key: value for key, value in described.items() if value}


def generate() -> str:
  # importing `qa` reads the project of the current folder: not this repository's
  here = os.getcwd()
  os.chdir("/")
  try:
    from qaboard.qa import qa
    return json.dumps(command_of("qa", qa), indent=1, ensure_ascii=False) + "\n"
  finally:
    os.chdir(here)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--check", action="store_true", help="fail when the file isn't up to date, and don't write it")
  args = parser.parse_args()
  reference = generate()
  if args.check:
    if not REFERENCE.exists() or REFERENCE.read_text(encoding="utf-8") != reference:
      sys.exit(f"{REFERENCE.relative_to(ROOT)} isn't up to date: run `uv run tests/scripts/cli_reference.py`, and commit it")
  else:
    REFERENCE.parent.mkdir(exist_ok=True)
    REFERENCE.write_text(reference, encoding="utf-8")


if __name__ == "__main__":
  main()
