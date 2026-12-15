# deployments/CLAUDE.md
Deploying the server: compose env files, `deploy.py`, and the Helm chart in
`charts/qaboard/` (`charts/CLAUDE.md`). Generic server docs: `website/docs/backend-admin/`; what's still
site-specific: `docs/known-issues.md`; limits: `docs/warts.md` (Deployments, services, charts).
The sites' overlays, runbooks and site packages live in their site repositories, cloned next to this one
(SIRC: `qaboard-site-sirc`, DSK: `qaboard-site-dsk`): their pipelines deploy from the qaboard commit they pin.
`sirc/cli/` is only a stub, for old requirements of the SIRC site package: it builds the package from its site
repository (`sirc/cli/README.md`). Nothing else of the sites goes back here.

## Compose
```bash
# Zero-downtime deploys, one env file per environment (compose files, project, replicas, QABOARD_IMAGE...)
deployments/deploy.py deployments/production.env up [--version X] [--build] [--init]
deployments/deploy.py <env file> status|rollback|restore-db|seed-db|maintenance on/off|compose ...
docker compose --env-file deployments/production.env ps
```
- `production.env` is the generic single-host deployment (CI deploys it in its `docker` job); `example.yml` a site
  overlay to copy; `quickstart/compose.yml` the laptop quickstart.
- A site deploys with its repository's files: `deploy.py <site env file> up`, overlays `-f <site repo>/<site>/<site>.yml`
  (SIRC dev stack: `source ../qaboard-site-sirc/sirc/.envrc`, then `docker compose -f docker-compose.yml -f development.yml -f ../qaboard-site-sirc/sirc/sirc.yml up -d`).
- Runbooks (internal, per site): in the site repositories (SIRC: `qaboard-site-sirc/sirc/runbooks/README.md`). Never in `website/`.

## Images
GitHub CI publishes the images to `ghcr.io/<owner>/qaboard`, tagged `<service>-<sha8>` on master, `<service>` once
every job passed, `<service>-<version>` for releases; and the chart to `oci://ghcr.io/<owner>/charts/qaboard`.
Compose and the chart default to `ghcr.io/samsung/qaboard`; `QABOARD_IMAGE` / `image.repository` override it.
