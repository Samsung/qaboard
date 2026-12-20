#!/usr/bin/env python3
"""
PostToolUse hook (.claude/settings.json, after Edit|Write|MultiEdit): lints the file Claude just edited, like CI does.
- webapp/**/*.{js,jsx,ts,tsx}: oxlint, with webapp/.oxlintrc.json (as `npm run lint`)
- backend/**/*.py, qaboard/**/*.py: ruff, with [tool.ruff] in pyproject.toml (as `ruff check backend qaboard`)
Silent when the file is clean, isn't linted, or the linter isn't installed. On lint errors: prints them on stderr and
exits 2, which Claude Code shows to Claude. Standard library only.

In a git worktree (e.g. .claude/worktrees/<name>), which has no .venv nor node_modules, it uses the linters of the
main checkout (or of $CLAUDE_PROJECT_DIR), with the worktree's configuration.
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

JS_SUFFIXES = {'.js', '.jsx', '.ts', '.tsx'}
# what ruff excludes and folders nobody lints
SKIPPED_DIRS = {'node_modules', '.venv', 'venv', '__pycache__', '.git', 'build', 'dist', 'build-image-viewer'}
TIMEOUT = 20  # seconds: past that, say nothing rather than slow every edit


def repo_root(path: Path) -> Optional[Path]:
  """The checkout the file is in: the closest folder with pyproject.toml and webapp/"""
  for parent in path.parents:
    if (parent / 'pyproject.toml').is_file() and (parent / 'webapp').is_dir():
      return parent
  return None


def candidate_roots(root: Path):
  """Where the linters may be installed: this checkout, the main checkout of a worktree, the project's folder"""
  yield root
  parts = root.parts
  if '.claude' in parts and 'worktrees' in parts:
    i = parts.index('.claude')
    if i + 1 < len(parts) and parts[i + 1] == 'worktrees':
      yield Path(*parts[:i])
  if os.environ.get('CLAUDE_PROJECT_DIR'):
    yield Path(os.environ['CLAUDE_PROJECT_DIR'])


def find_tool(root: Path, relative: str) -> Optional[Path]:
  for base in candidate_roots(root):
    tool = base / relative
    if tool.is_file() and os.access(tool, os.X_OK):
      return tool
  return None


def run(command, cwd: Path) -> int:
  try:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT)
  except (OSError, subprocess.TimeoutExpired):
    return 0
  if result.returncode == 0:
    return 0
  output = (result.stdout + result.stderr).strip()
  print(f"{Path(command[0]).name} found problems in {command[-1]} (CI fails on them):\n{output}", file=sys.stderr)
  return 2


def main() -> int:
  try:
    event = json.load(sys.stdin)
  except ValueError:
    return 0
  file_path = ((event or {}).get('tool_input') or {}).get('file_path')
  if not file_path:
    return 0
  path = Path(file_path)
  if not path.is_absolute():
    path = Path(event.get('cwd') or os.getcwd()) / path
  path = path.resolve()
  if not path.is_file():
    return 0
  root = repo_root(path)
  if root is None:
    return 0
  rel = path.relative_to(root)
  if SKIPPED_DIRS.intersection(rel.parts[:-1]) or any(p.endswith('.egg-info') for p in rel.parts):
    return 0

  if path.suffix == '.py' and rel.parts[0] in ('backend', 'qaboard'):
    ruff = find_tool(root, '.venv/bin/ruff')
    # from the root, with this checkout's pyproject.toml: its per-file-ignores match paths from there
    return run([str(ruff), 'check', '--force-exclude', '--no-fix', str(rel)], cwd=root) if ruff else 0

  if path.suffix in JS_SUFFIXES and rel.parts[0] == 'webapp':
    oxlint = find_tool(root, 'webapp/node_modules/.bin/oxlint')
    webapp = root / 'webapp'
    return run([str(oxlint), str(path.relative_to(webapp))], cwd=webapp) if oxlint else 0

  return 0


if __name__ == '__main__':
  sys.exit(main())
