# The `qaboard` Python package
The `qa` CLI and the SDK (`qaboard.start_run()`): they run your code, and send its results to a QA-Board server. To use
them, read the [docs](https://samsung.github.io/qaboard/docs/introduction). This page is for people who change them.

## Where things are
Most modules start with a docstring that says how the feature works. The main ones:

| | |
|---|---|
| `qa.py` | The `qa` commands, made with [Click](https://click.palletsprojects.com) |
| `config.py` | What we know of the current project: its *qaboard.yaml*, the commit, where to store results, whether we run in CI |
| `active_run.py` | The SDK: `start_run()` and what you log to a run |
| `api.py`, `payloads.py` | Talk to the server, and what we send it with results |
| `iterators.py` | Finds the inputs of batches, and iterates over tuning parameters |
| `conventions.py` | Where results are saved, and other names the server must know too |
| `git.py` | Calls `git` |
| `optimize.py`, `bit_accuracy.py` | `qa optimize` and `qa check-bit-accuracy` |
| `runners/` | Where batches run: locally, LSF, Dask, Celery, Kubernetes |
| `gate/` | `qa gate` |
| `evidence/`, `mcp_server.py` | `qa mcp`, and the answers it gives agents |
| `integrations/` | Code that logs with MLflow or W&B, sent to QA-Board |
| `sample_project/` | The project `qa init` starts from, that the tests run |

The package's metadata, dependencies and extras are in [`pyproject.toml`](../pyproject.toml).

## Development
From the top level of the repository:
```bash
uv sync --extra dev                  # installs the package from your checkout, editable
uv run qa --help
uv run green tests.test_config       # some tests; all of them: uv run green tests
uv run ruff check qaboard && uv run ty check
```
To use your checkout from another project's environment: `uv pip install --editable /path/to/qaboard`.

The rules to follow (what a module may import, tests' shared state, what's an API) are in [CLAUDE.md](CLAUDE.md).
