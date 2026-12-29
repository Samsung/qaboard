# To-do lists

What's left to do, by area. Each file has the same sections, in this order. An entry's section says **who can act on it**:

| Section | What goes there | Who takes it |
|---|---|---|
| **To fix** | We know what's wrong and what the fix is | Anyone, people or agents: no need to ask |
| **To decide** | A product or API choice, a trade-off, a new feature | The owner decides, then it moves to **To fix** or goes away |
| **To check** | Never tried on the real thing (a cloud bucket, a cluster, a GPU, Safari...), or a cause not proven | Whoever has the hardware or the account |
| **Waiting** | Blocked by something outside: an upstream release, old versions still in use | Nobody, until it happens: try again when you upgrade dependencies |
| **Known limits** | True, and accepted for now: no work planned. Read them before you change the code around | Nobody. Move one to **To decide** if it starts to hurt |

## Areas

| File | About |
|---|---|
| [security.md](security.md) | Who can read, change or run what; what outsiders learn |
| [backend.md](backend.md) | The server and its API, the settings API |
| [cli-sdk.md](cli-sdk.md) | `qa`, runs created from code, logged media, the W&B and MLflow shims, local changes |
| [inputs.md](inputs.md) | Inputs, collections, metadata, thumbnails, inputs in buckets |
| [annotations.md](annotations.md) | Annotations, layers over images, collections of regions and their runs |
| [storage.md](storage.md) | Results sent over HTTP, projects' buckets, exports, quotas |
| [runners.md](runners.md) | Agents, Kubernetes, Dask, LSF, Celery, system metrics, `qa doctor` |
| [webapp.md](webapp.md) | Pages, viewers, the app of `qa mcp`, performance, accessibility, dependencies |
| [deployments.md](deployments.md) | Images, compose, the chart, what's specific to a site |
| [docs.md](docs.md) | The docs site and its screenshots |

## Adding and removing entries

- **Add what you find but don't fix**, in the file of its area and the section above that fits. Not sure it should be
  fixed? **To decide**. Say what is wrong, where (quote the code: line numbers drift) and what you'd do.
- **Delete what you fix**, in the same pull request. If a part is left, keep only that part. No "done" entries: git has them.
- **An entry is one thing.** When only a part of a long entry can be fixed, split it.
- **Check an entry before you work on it**: some are old, and their reasons can be wrong.
- Tags at the end: effort **S** (an hour), **M** (a day) or **L** (more), and what the fix changes: *behaviour* (what users
  or admins see), *API* (HTTP routes, `qa` options, qaboard.yaml), *no change*. Older entries don't all have them.
- These files are public: no internal host names, people or secrets.

Longer plans are elsewhere: `docs/quality-ledger-plan.md`, `docs/evals-and-reviews-plan.md`, `docs/data-plan.md`, and the
"left" sections of `docs/design/` and `docs/rfcs/`.
