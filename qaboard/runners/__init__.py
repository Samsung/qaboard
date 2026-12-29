from .job import Job, JobGroup
from .base import BaseRunner
from .lsf import LsfRunner
from .local import LocalRunner
from .celery import CeleryRunner
from .dask_runner import DaskRunner
from .kubernetes import KubernetesRunner

# qaboard/completion.py's RUNNERS lists them too: it doesn't import the runners
BUILTIN_RUNNERS: dict[str, type[BaseRunner]] = {
    'local': LocalRunner,
    'lsf': LsfRunner,
    'celery': CeleryRunner,
    'dask': DaskRunner,
    'kubernetes': KubernetesRunner,
}
# The entry points of site packages' runners, named like the runner (website/docs/installation.mdx#site-runners)
SITE_RUNNERS_GROUP = 'qaboard.runners'


def site_runners() -> dict[str, type[BaseRunner]]:
    """
    The runners that site packages add, for one site's own systems, in their pyproject.toml:
        [project.entry-points."qaboard.runners"]
        windows = "qaboard_site_mysite.windows:WindowsRunner"
    Not with QABOARD_IGNORE_SITE, and they can't replace qaboard's runners. One that fails to load is left out, with a
    warning. We'd rather have runners in qaboard than in sites: the server only stops the batches of its own runners.
    """
    from ..site_config import site_entry_points, ignores_site
    if ignores_site():
        return {}
    found: dict[str, type[BaseRunner]] = {}
    for entry_point in site_entry_points(SITE_RUNNERS_GROUP):
        if entry_point.name in BUILTIN_RUNNERS or entry_point.name in found:
            continue
        try:
            found[entry_point.name] = entry_point.load()
        except Exception as e:
            from .. import ui
            ui.warning(f"The runner {entry_point.name} of your site package can't be loaded ({entry_point.value}): {type(e).__name__}: {e}")
    return found


runners: dict[str, type[BaseRunner]] = {**BUILTIN_RUNNERS, **site_runners()}


def __getattr__(name: str):
    """
    `from qaboard.runners import JenkinsWindowsRunner`, as before the windows runner moved to SIRC's site package:
    it comes from there (jenkins_windows.py), or an ImportError says where it went. Imported only when asked for: the site
    package imports qaboard.runners, and most installs don't have it. To remove with jenkins_windows.py (docs/todo/runners.md).
    """
    if name == 'JenkinsWindowsRunner':
        # by name, like jenkins_windows.py: type checkers don't see what that module becomes
        import importlib
        return importlib.import_module(f'{__name__}.jenkins_windows').JenkinsWindowsRunner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def unknown_runner(name: str) -> str:
    """Why there is no runner by that name, and the ones there are"""
    return (f"There is no runner named {name!r}. The runners are {', '.join(f'`{r}`' for r in sorted(runners))}. "
            f"Your site package can add runners (entry points {SITE_RUNNERS_GROUP}).")


def runner_class(name: str) -> type[BaseRunner]:
    """The runner by that name. ValueError (unknown_runner) when there is none."""
    try:
        return runners[name]
    except KeyError:
        raise ValueError(unknown_runner(name)) from None
