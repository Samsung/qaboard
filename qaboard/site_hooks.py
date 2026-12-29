"""
What a site package does when a run ends, e.g. to register its outputs in the site's own database: entry points named
`after_run*` in the group "qaboard.hooks" (which has `fix_permissions` too: compat.py)

    def after_run(run_context, input_files: dict, outputs_manifest: dict) -> None:
        ...

    [project.entry-points."qaboard.hooks"]
    after_run = "my_site.hooks:after_run"

`qa run` and `qa postprocess` call them once the run's results are saved and sent, also with --offline and for runs that failed
(run_context.obj says). `input_files` and `outputs_manifest` are its manifests: {path: {"st_size", "md5"...}} (manifests.py).
"""
from functools import lru_cache
from typing import Callable

from .site_config import ignores_site, site_entry_points


@lru_cache(maxsize=None) # reset by reset_process_state() in _testing.py
def after_run_hooks() -> tuple[tuple[str, Callable], ...]:
  """Those installed here, none with QABOARD_IGNORE_SITE. Those that don't load are skipped, with a warning."""
  if ignores_site():
    return ()
  hooks = []
  for entry_point in site_entry_points("qaboard.hooks"):
    if not entry_point.name.startswith("after_run"):
      continue
    try:
      hooks.append((entry_point.name, entry_point.load()))
    except Exception as e:
      from .ui import warning
      warning(f"Could not load your site package's {entry_point.name} hook: {type(e).__name__}: {e}")
  return tuple(hooks)


def after_run(run_context, input_files: dict, outputs_manifest: dict) -> None:
  """The run is over and its results are sent: a hook that fails only gives a warning"""
  for name, hook in after_run_hooks():
    try:
      hook(run_context, input_files, outputs_manifest)
    except Exception as e:
      from .ui import warning
      warning(f"Your site package's {name} hook failed: {type(e).__name__}: {e}")
