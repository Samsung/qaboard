# charts/CLAUDE.md
The Helm chart, `charts/qaboard/`. Images and compose deployments: `deployments/CLAUDE.md`. Docs:
`website/docs/backend-admin/kubernetes.mdx`.

- `qaboard/files/qaboard.conf` is a copy of the compose stack's nginx config, kept by hand: `services/nginx/CLAUDE.md`.
- Laptop quickstart: `qaboard/quickstart.yaml` on a kind cluster from `qaboard/kind.yaml` (commands at the top of
  `quickstart.yaml`). Not for production: see `values.yaml`.
- CI: the `helm` job lints and validates `ci/*.yaml` and `quickstart.yaml` (`helm lint`, kubeconform): cover a new value
  there. `helm-e2e` installs the quickstart and runs `.github/scripts/helm_e2e.py`, with `--kubernetes` for batches the
  server starts without a shared storage, `--smart-search` for `embeddings.enabled`.
- Site values: `<site>/values.yaml` in the site's site directory (the example: `deployments/example/values.yaml`, rendered by CI).
