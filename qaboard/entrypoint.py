"""The project's entrypoint (qa/main.py): importing it, and asking it the inputs' metadata"""
from functools import lru_cache
import os
import sys
import traceback
from pathlib import Path


class FailingEntrypoint:
  def run(self, context):
    return {"is_failed": True}
  def postprocess(self, metrics, context):
    return {"is_failed": True}


def entrypoint_module(config):
  entrypoint = config.get('project', {}).get('entrypoint')
  if not entrypoint:
    from .ui import error
    error("No entrypoint in qaboard.yaml.", hint="Add it to qaboard.yaml:\nproject:\n  entrypoint: my_main.py")
    return FailingEntrypoint()
  else:
    entrypoint = Path(entrypoint)
  return entrypoint_module_path(entrypoint)


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
@lru_cache(maxsize=128)
def entrypoint_module_path(entrypoint):
  """Lazily returns the entrypoint module defined in a qaboard config"""
  import importlib.util
  try:
      name = f'qaboard-entrypoint'
      # https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly
      spec = importlib.util.spec_from_file_location(name, entrypoint)
      assert spec and spec.loader
      module = importlib.util.module_from_spec(spec)
      sys.path.insert(0, os.path.abspath(str(entrypoint.parent)))
      spec.loader.exec_module(module)
  except Exception:
      exc_type, exc_value, exc_traceback = sys.exc_info()
      from .ui import echo, error
      echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
      error(f"Could not import the entrypoint {entrypoint}: {exc_type.__name__ if exc_type else 'error'}: {exc_value}",
            hint=f"{entrypoint} must implement a `run(context)` function, and optionally `postprocess` / `metadata(context)` / `iter_inputs`. "
                 "The tutorial: https://samsung.github.io/qaboard/docs")
      return FailingEntrypoint()
  return module


def _metadata_takes_context(metadata_fn) -> bool:
  """
  metadata(context) gets the RunContext, like run(context).
  For backward compatibility we still support metadata(absolute_input_path, database, input_path).
  """
  import inspect
  try:
    parameters = inspect.signature(metadata_fn).parameters.values()
  except (TypeError, ValueError): # e.g. some builtins/C extensions: assume the old API
    return False
  if any(p.kind == p.VAR_POSITIONAL for p in parameters):
    return False
  positional = [p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
  required = [p for p in positional if p.default is p.empty]
  return len(required) <= 1 and len(positional) < 3


# TODO: consider using @lru_cache since it's called twice within qa batch,
#       but config is not hashable... we'd need to pass a path to the entrypoint
def input_metadata(context, config, *legacy_args):
  """
  Calls the entrypoint's metadata() for the input of a RunContext.
  When listing a batch, the context doesn't have an output_dir or click_context yet.
  Old callers use input_metadata(absolute_input_path, database, input_path, config).
  """
  if legacy_args:
    from .run import RunContext
    absolute_input_path, database, config = Path(context), Path(config), legacy_args[-1] # legacy_args: (input_path, config)
    context = RunContext(type='default', input_path=absolute_input_path, database=database, platform='', configurations=[])
  entrypoint_module_ = entrypoint_module(config)
  if hasattr(entrypoint_module_, 'metadata'):
    try:
      if _metadata_takes_context(entrypoint_module_.metadata):
        metadata = entrypoint_module_.metadata(context)
      else:
        metadata = entrypoint_module_.metadata(context.input_path, context.database, context.rel_input_path)
      if metadata is None:
        metadata = {}
    except Exception:
      exc_type, exc_value, exc_traceback = sys.exc_info()
      from .ui import echo, error
      echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
      error(f"The `metadata` function of your entrypoint raised {exc_type.__name__ if exc_type else 'an exception'}: {exc_value}")
      metadata = {}
  # We don't fall back to iter_inputs' metadata: it loops easily if users use iter_inputs_at_path.
  # Let's ask users to be explicit
  else:
    metadata = {}
  # update to metadata
  metadata["input_path"] = str(context.input_path)
  metadata["rel_input_path"] = str(context.rel_input_path)
  return metadata
