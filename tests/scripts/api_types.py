#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""
TypeScript types of the server's answers, from their description, for the web app:
backend/backend/openapi.yaml (components.schemas) => webapp/src/api/schema.d.ts

  uv run tests/scripts/api_types.py           # after a change to openapi.yaml's schemas
  uv run tests/scripts/api_types.py --check   # is it up to date? (tests/test_api_types.py, in CI)

integration_tests/test_openapi.py checks that the server's answers are what openapi.yaml says. What the web app makes of
them is in webapp/src/api/types.d.ts.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "backend" / "backend" / "openapi.yaml"
TYPES = ROOT / "webapp" / "src" / "api" / "schema.d.ts"
HEADER = """// Generated from backend/backend/openapi.yaml by tests/scripts/api_types.py: change the description there, then run it.
// The server's answers, as they arrive. What the web app makes of them: types.d.ts
"""
SCALARS = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean", "null": "null"}
REF = "#/components/schemas/"


def comment(text: str | None, indent: str) -> str:
  if not text:
    return ""
  words, lines = re.sub(r"\s+", " ", text).strip().replace("*/", "* /").split(" "), [""]
  for word in words:
    if len(indent) + len(lines[-1]) + len(word) > 112:
      lines.append("")
    lines[-1] += (" " if lines[-1] else "") + word
  if len(lines) == 1:
    return f"{indent}/** {lines[0]} */\n"
  return f"{indent}/**\n" + "".join(f"{indent} * {line}\n" for line in lines) + f"{indent} */\n"


def union(types: list[str]) -> str:
  return " | ".join(dict.fromkeys(types))


def type_of(schema: dict, indent: str = "") -> str:
  if "$ref" in schema:
    return schema["$ref"].removeprefix(REF)
  if "const" in schema:
    return json.dumps(schema["const"])
  if "enum" in schema:
    return union([json.dumps(value) for value in schema["enum"]])
  for key, join in (("allOf", " & "), ("oneOf", " | "), ("anyOf", " | ")):
    if key in schema:
      return join.join(f"({part})" if "|" in (part := type_of(option, indent)) and key == "allOf" else part for option in schema[key])
  kinds = schema.get("type")
  if kinds is None:
    return object_of(schema, indent) if "properties" in schema else "unknown"
  return union([array_of(schema, indent) if kind == "array" else object_of(schema, indent) if kind == "object" else SCALARS[kind]
                for kind in ([kinds] if isinstance(kinds, str) else kinds)])


def array_of(schema: dict, indent: str) -> str:
  return f"Array<{type_of(schema.get('items') or {}, indent)}>"


def key(name: str) -> str:
  return name if re.fullmatch(r"[A-Za-z_$][\w$]*", name) else json.dumps(name)


def object_of(schema: dict, indent: str) -> str:
  others, properties = schema.get("additionalProperties"), schema.get("properties")
  # any: what's inside is the projects' (qaboard.yaml, metadata...), nobody describes it
  values = "any" if others is True else type_of(others, indent) if others else None
  if not properties:
    return f"Record<string, {values or 'any'}>"
  required, inner = set(schema.get("required") or []), indent + "  "
  lines = "".join(f"{comment(p.get('description'), inner)}{inner}{key(name)}{'' if name in required else '?'}: {type_of(p, inner)};\n"
                  for name, p in properties.items())
  if values:
    # what isn't described: an index signature must accept the described ones too
    lines += f"{inner}[key: string]: {'any' if values == 'any' else 'unknown'};\n"
  return f"{{\n{lines}{indent}}}"


def generate() -> str:
  schemas = yaml.safe_load(SPEC.read_text(encoding="utf-8"))["components"]["schemas"]
  return HEADER + "".join(f"\n{comment(schema.get('description'), '')}export type {name} = {type_of(schema)};\n" for name, schema in schemas.items())


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--check", action="store_true", help="fail when the file isn't up to date, and don't write it")
  types = generate()
  if parser.parse_args().check:
    if not TYPES.exists() or TYPES.read_text(encoding="utf-8") != types:
      sys.exit(f"{TYPES.relative_to(ROOT)} isn't up to date: run `uv run tests/scripts/api_types.py`, and commit it")
  else:
    TYPES.write_text(types, encoding="utf-8")


if __name__ == "__main__":
  main()
