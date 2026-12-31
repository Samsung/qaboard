import os
import json
import copy
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Any

import click

# INPUT_REGION: the extra parameter with the region of its input a run is about (RunContext.annotation)
# INPUT_ANNOTATIONS: the one with what its batch asked of annotations: {"sets": [...], "labels": [...]} (qaboard/run_annotations.py)
from .matching import INPUT_ANNOTATIONS, INPUT_REGION, is_region
from .conventions import serialize_config, output_dirs_for_input_part
from .attempts import latest_dir
from .payloads import sent_input_metadata
from .utils import merge
from .entrypoint import input_metadata
from .pipelines import PIPELINE_INPUT, PIPELINE_TYPE, is_step

def _win_normalize(p: Path) -> Path:
    """Strip Windows extended-length prefixes (`\\\\?\\UNC\\` -> `\\\\`, `\\\\?\\` -> ``) so resolved paths compare with .relative_to(); for path COMPARISON only (plain form may exceed MAX_PATH)."""
    s = str(p)
    if s.startswith('\\\\?\\UNC\\'):
        return type(p)('\\\\' + s[8:])
    if s.startswith('\\\\?\\'):
        return type(p)(s[4:])
    return p


def _bucket_location(database):
    from .bucket_inputs import location
    return location(database)


def _fetch_bucket_input(database, input_path):
    from . import bucket_inputs
    if not bucket_inputs.is_downloaded(database):
        return
    import click
    try:
        bucket_inputs.fetch(database, input_path, echo=lambda message: click.echo(message, err=True))
    except bucket_inputs.BucketInputsError as e:
        from .ui import fail
        fail(str(e))


@dataclass
class RunContext:
    """
    All the information describing a single `qa run`.
    It will be passed to the user's run(context) function.
    """
    type: str
    input_path: Path             # absolute path to the input
    database: Path               # path to the database

    platform: str               # defaults to linux/windows

    configurations: list[Any]   # list of "configurations", meaning is user-defined 
    extra_parameters: dict[str, Any] = field(default_factory=dict)  # used for tuning

    batch: str | None = None # the name of the --batch it comes from

    input_metadata: dict = field(default_factory=dict)
    click_context: click.Context | None = None

    # If we're in a batch, how we want the job to be executed by an async job runner
    # TODO: At some point we may prefer to give users tuning parameters via "configurations" only,
    #       to make the API easier... then we'd introduce something like this
    # has_tuning: Bool       # whether the run was provided tuning parameters
    #       Then we'd need to introduce has_tuning as a database field, and change how the frontend displays results
    #       > Or IMHO it's simpler to stay backward compatible and restore configurations/extra_params in api.py...
    job_options: dict[str, Any] = field(default_factory=dict)   # TODO: use a "JobOptions"?

    # Where to save results
    output_dir: Path = Path()

    # How the run is translated into a command to be executed
    command: str | None = None
    # command: Optional[Union[str, List[str]]] = None  # maybe at some point?

    # QA-Board ID
    id: str | None = None
    # what links name the run by (qaboard/public_ids.py): chosen by `qa run` before QA-Board knows the run, then the
    # one QA-Board answered (a run it knew keeps its own). None with servers from before public ids
    public_id: str | None = None

    # When the input comes from a collection of the batch (`collections: [night/hard@2]`): the reference, as written,
    # the version it resolved to when the batch started, and the collection's id: names can be reused after a rename
    # (qaboard/input_collections.py). Set by `qa batch`, that sends them when it creates the run: not in `qa run`.
    collection: str | None = None
    collection_version: int | None = None
    collection_id: int | str | None = None
    # The annotation the run is about: of a batch with `one_run_per: annotation`, or whose collection has members about a region of their input.
    # {region, labels, id, set, version, description?, color?}, only its region and no labels when a script made it. None for a run on its whole input.
    # `region` is a box, {type: 'bbox', x, y, w, h} in the input's pixels (as shown: EXIF orientation and videos' rotation applied), or some time of a
    # sound or a video, {type: 'interval', start, end} in seconds from its start (`end` excluded), with x, y, w, h when it's also a box in the picture.
    # The region is in the run's extra parameters too, `input_region` (INPUT_REGION): it makes it another run than the whole input's, or another region's. For an annotation of a batch, with its id: two at the same place are two runs.
    annotation: dict[str, Any] | None = None
    # Those of the run's input that the batch's `annotations` keep, like the one above: [] when there are none. None when the batch didn't ask for any
    # (qaboard/run_annotations.py)
    annotations: list[dict[str, Any]] | None = None
    # when QA-Board gave them, by its clock
    annotations_at: str | None = None

    def __post_init__(self):
        region = (self.extra_parameters or {}).get(INPUT_REGION)
        if self.annotation is None and is_region(region):
            about = {key: value for key, value in region.items() if key != 'annotation'}
            self.annotation = {**({'id': region['annotation']} if region.get('annotation') else {}), 'labels': [], 'region': about}

    @property
    def rel_input_path(self):
        """Returns the input's relative path from the database"""
        return _win_normalize(self.input_path).relative_to(_win_normalize(self.database))

    @property
    def input(self) -> str:
        """The input's path relative to the database, as given to `qa run --input` and in batches: like `Run.input` (qaboard/results.py)"""
        return self.rel_input_path.as_posix()

    @property
    def output_directory(self):
        return self.output_dir

    def asdict(self):
      self_dict = asdict(self)
      # this method is used for qa batch --list, before we have any idea about those members,
      # so they'll all be empty because uninitialized.. better not show them
      del self_dict['input_metadata']
      del self_dict['click_context']
      self_dict['rel_input_path'] = self.rel_input_path
      return self_dict



    def ran(self):
        return (self.output_dir / 'metrics.json').exists()

    def is_failed(self, verbose=False):
      metrics_path = self.output_dir / 'metrics.json'
      if not metrics_path.exists():
        # NFS: a job on another host wrote the files, and this host may still remember that they didn't exist, e.g.
        # when `qa batch` looked for the attempt's directory before starting the job. Reading the folders asks the server.
        for directory in (self.output_dir.parent, self.output_dir):
          try:
            os.listdir(directory)
          except OSError:
            pass
      if metrics_path.exists():
          # try to load the metrics file
          try:
            with metrics_path.open() as f:
              is_failed = json.load(f).get('is_failed', True)
          except (OSError, ValueError): # empty/corrupt file (run killed before reporting), or a read race on the cluster
            if verbose:
              from .ui import error
              error(f'Failed run of {self.rel_input_path}: could not parse {metrics_path}. The run was likely killed before it saved its metrics.')
            return True

          # report failure
          if verbose and is_failed:
            from .ui import error
            error(f"Failed run of {self.rel_input_path}. Its log: {self.output_directory}/log.txt")
          return is_failed
      else:
          if verbose:
            if not self.output_dir.exists():
              from .ui import error
              error(f"Failed run of {self.rel_input_path}: its folder doesn't exist ({self.output_dir}).",
                    hint="The run may not have started (see its command's output above), or the disk or your quota is full.")
            else:
              from .ui import error
              error(f"Failed run of {self.rel_input_path}: no {metrics_path}. The run was likely killed before it saved its metrics.", hint=f"Its log: {self.output_dir / 'log.txt'}")
          return True

    @staticmethod
    def from_api_output(output: dict):
        from qaboard.api import url_to_dir
        return RunContext(
            input_path=Path(output['test_input_path']),
            # (in a bucket: the folder that stands for it here, qaboard/bucket_inputs.py)
            database=_bucket_location(output['test_input_database']) or output['test_input_database'],
            input_metadata=output.get('test_input_metadata', {}),
            configurations=output['configurations'],
            extra_parameters=output['extra_parameters'],
            platform=output['platform'],
            output_dir=url_to_dir(output['output_dir_url']),
            type=output['output_type'],
            click_context=None,
        )


    @staticmethod
    def from_click_run_context(ctx, config):
        if ctx.params['input_path'].is_absolute():
            database_str, *input_path_parts = ctx.params['input_path'].parts
            database = Path(database_str)
            input_path = Path(*input_path_parts)
            ctx.obj["database"] = database
        else:
            database = ctx.obj['database']
            input_path = ctx.params['input_path']
        
        database_is_absolute = database.is_absolute()
        # we resolve all the time to handle users that ask for both //db/path and /db//path ...
        database = database.resolve()
        if database_is_absolute:
            # for relative database paths we don't want an absolute path ending up in the QA-Board database...
            # note that right now .obj is the info that will get send there
            # (without the `\\?\UNC\` prefix resolve() can keep on Windows, or the server stores two names for one database)
            ctx.obj["database"] = _win_normalize(database)
        input_path_absolute = (database / input_path).resolve()
        # pipelines that give no input work on what their steps say
        is_pipeline_input = ctx.obj.get('input_type') == PIPELINE_TYPE and input_path_absolute.name == PIPELINE_INPUT
        # an input in a bucket: downloaded now, if this machine doesn't have it yet (qaboard/bucket_inputs.py)
        if not is_pipeline_input:
            _fetch_bucket_input(database, input_path)
        if not input_path_absolute.exists() and not is_pipeline_input:
            from .ui import fail
            fail(f"The input {input_path} doesn't exist: no {input_path_absolute}",
                 hint=f"Inputs are relative to the database ({database}): give another --input, or --database.")

        if not ctx.params.get('output_path'):
            try:
                _win_normalize(input_path_absolute).relative_to(_win_normalize(database))
            except ValueError:
                from .ui import fail
                fail(f"The input {input_path_absolute} is outside the database {database}.", hint="Give an input in the database, or --database, or --output.")

            output_dir = ctx.obj['batch_conf_dir'] / output_dirs_for_input_part(
                input_path,
                # we really prefer keeping relative paths as-is
                database if database_is_absolute else ctx.obj['database'],
                config,
            )
            # we don't want people using ../ in the input causing issues
            # (normalized so the `\\?\UNC\` prefix Windows keeps for not-yet-existing paths doesn't break the comparison)
            try:
                _win_normalize(output_dir.resolve()).relative_to(_win_normalize(ctx.obj['batch_conf_dir'].resolve()))
            except ValueError:
                from .ui import fail
                fail(f"The run's folder {output_dir} would be outside the batch's folder {ctx.obj['batch_conf_dir']}.", hint="Don't use `..` in --input, or give an --output.")

            # a run that was done again is in its latest attempt's directory: `qa run` reserves the next
            output_dir = latest_dir(output_dir)
        else:
            output_dir = ctx.params.get('output_path')

        # Forwarded CLI arguments, e.g.: qa run -i image.jpg --args-for-wrapped-code
        extra_parameters = {}
        if ctx.params.get('forwarded_args'):
            extra_parameters["forwarded_args"] = ctx.params["forwarded_args"]
        extra_parameters.update(ctx.obj["extra_parameters"])
        ctx.obj["extra_parameters"] = extra_parameters
        run_context = RunContext(
            input_path=input_path_absolute,
            database=database,
            configurations=ctx.obj["configurations"],
            extra_parameters=extra_parameters,
            platform=ctx.obj["platform"],
            output_dir=output_dir,
            type=ctx.obj['input_type'],
            click_context=ctx,
        )
        if given := ctx.meta.get('annotations'):
            from .run_annotations import told
            annotation, run_context.annotations, run_context.annotations_at = given
            run_context.annotation = annotation or run_context.annotation
            # what `qa batch` said when it created the run
            ctx.obj.update(told(run_context.annotation, run_context.annotations, run_context.annotations_at))
        # FIXME: workaround for one project, inputs with /tv/ in their path skip metadata() and get no input_metadata.
        #        It's an easy fix on its side, then we remove this special case (docs/todo/deployments.md).
        #        Nothing else in qaboard depends on it. Note that `qa batch` still calls metadata() for those inputs when filtering.
        if "/tv/" not in str(input_path) and not (is_pipeline_input and not input_path_absolute.exists()):
            run_context.input_metadata = sent_input_metadata(input_metadata(run_context, config))

        # for backward compatibility we need obj to behave nicely as the run_context...
        # it's also what we send to the API for now...
        ctx.obj["output_directory"] = run_context.output_dir
        ctx.obj["input_metadata"] = run_context.input_metadata
        ctx.obj["absolute_input_path"] = run_context.input_path
        ctx.obj["input_path"] = run_context.rel_input_path
        return run_context

    @property
    def dryrun(self):
        return self.click_context.obj['dryrun']  # ty: ignore[missing-union-attribute]: set once the run starts

    @property
    def forwarded_args(self):
        return self.params.get("forwarded_args", [])


    @property
    def configs(self):
        # what QA-Board adds to tell runs apart isn't for the project's code: it reads .annotation and .annotations
        _extra_parameters = {key: value for key, value in copy.deepcopy(self.extra_parameters or {}).items()
                             if key != INPUT_ANNOTATIONS and not (key == INPUT_REGION and is_region(value))}
        if _extra_parameters:
            if "_configs" in _extra_parameters:
                _extra_parameters_configs = _extra_parameters.pop("_configs")
                # the other tuning parameters, without _configs (also kept out of .params)
                return [*self.configurations, *_extra_parameters_configs, *([_extra_parameters] if _extra_parameters else [])]
            else:
                return [*self.configurations, _extra_parameters]
        else:
            return self.configurations

    @property
    def params(self):
        # TODO: cache it in self._parameters? but needs to ensure sync..
        parameters = {}
        for c in self.configs:
            # a pipeline's steps are not parameters: {run} would be a step's command
            if isinstance(c, dict) and not (self.type == PIPELINE_TYPE and is_step(c)):
                parameters = merge(c, parameters)
        return parameters

    # For backward compatibility and creative use to pass data around...
    @property
    def obj(self):
        # for now we use .obj to send data to the API
        # to ensure users can edit the metadata in run() and see it reflected...
        if self.click_context:
            self.click_context.obj['input_metadata'] = self.input_metadata
            _obj = self.click_context.obj
            _obj["forwarded_args"] = self.forwarded_args
            return _obj
        else:
            from .run_annotations import told
            return {
                **{key: value for key, value in self.asdict().items() if key not in ('annotation', 'annotations_at')},
                **told(self.annotation, self.annotations, self.annotations_at),
                "batch": self.batch,
                "rel_input_path": self.rel_input_path,
                # the API expects it to be relative for now... let's fix this when possible
                "input_path": self.rel_input_path,
                # backward compatibility with
                "output_directory": self.output_dir,
                "forwarded_args": self.forwarded_args,
                # backward compatibility with very old projects
                "configuration": serialize_config(self.configurations),
            }

