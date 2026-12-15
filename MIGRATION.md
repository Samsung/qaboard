# Migration Guide: Branch Unification

This document covers breaking changes from the branch unification
(merging master-sirc, master-korea into a single master).

## For SIRC Users

### CLI
- After the regular install, also install the site config, `qaboard-site-sirc` (its repository, cloned next to qaboard): the commands
  are in its `sirc/runbooks/README.md`.
- It moved out of `deployments/sirc/cli` (December 2026). Update requirements that install it from here:
  ```diff
  - qaboard-site-sirc @ git+ssh://git@gitlab-srv/common-infrastructure/qaboard#subdirectory=deployments/sirc/cli
  + qaboard-site-sirc @ git+ssh://git@gitlab-srv/common-infrastructure/qaboard-site-sirc#subdirectory=sirc/cli
  ```
  Meanwhile, the old one still works: `deployments/sirc/cli` is a stub that builds the package from its new repository.
- This auto-configures API URL (https://qa), port (5000), secrets path (! we dont support it anymore as part of the project config)
- All existing ENV var overrides continue to work

### Server
- Deployed by GitLab CI (staging, then production). By hand: `deployments/deploy.py <sirc env file> up` (its site repository),
  see its `sirc/runbooks/deployment.md`

### Docker Builds
Proxy/cert configuration is no longer hardcoded in Dockerfiles. Instead, `sirc.yml`
passes build args automatically. **No action needed** — just rebuild as usual with
the SIRC overlay:
```bash
docker compose -f docker-compose.yml -f ../qaboard-site-sirc/sirc/sirc.yml build
```
The overlay provides `PROXY_URL`, `CA_CERT_URL`, `NO_PROXY`, `GIT_SSL_VERIFY`,
`NODE_TLS_REJECT_UNAUTHORIZED`, and `QABOARD_EXTRA=sirc` as build args.

If you have custom certs in `services/cantaloupe/cert/`, those files are now
gitignored (only `.gitkeep` is tracked). Copy your certs back after cloning.
The SIRC/Samsung CA certificates that used to be committed there are now in SIRC's site repository, `sirc/certs/`.

### Development
`development.yml` no longer hardcodes SIRC values. `source ../qaboard-site-sirc/sirc/.envrc` sets them:
- `QABOARD_DEV_DB_HOST=qa`: the dev backend uses the production database (default: the `db` container)
- `QABOARD_DEV_USER="$(id -u):$(id -g)"`: user for the dev frontend container (default: root)
- `NODE_TLS_REJECT_UNAUTHORIZED=0` for the dev website

### Breaking Changes
- `--lsf-threads` renamed to `--lsf-max-threads` (already done on master-sirc)

## For DSK Users

### CLI
- After the regular install, also install the site config (the `qaboard[dsk]` extra does not exist):
```bash
pip install --upgrade qaboard-site-dsk  # its own repository
```
- This auto-configures the API URL (DSK's server)

### Server
- Deploy with: `docker compose -f docker-compose.yml -f production.yml -f ../qaboard-site-dsk/dsk/dsk.yml up`

### Docker Builds
Proxy/cert values are no longer hardcoded. Set `PROXY_URL`, `CA_CERT_URL`, and
`NO_PROXY` in your `.env` file or override them in DSK's site repository, `dsk/dsk.yml`.

### Configuration
- With SAML, set `QABOARD_SAML_DIR` (e.g. in DSK's site `.env`) to a directory with `settings.json`
  and `advanced_settings.json`. DSK's settings are in `backend/backend/api/saml/`.
- The nginx config is now mounted as `conf.d/dsk.conf`: the overlay pointed to a non-existent `qaboard.conf`.
  `/iiif/cde` is commented out until the `iiif-cde` service is restored in `dsk.yml`, nginx fails to start without it.

### Breaking Changes
- DB migration required: `is_ldap`/`is_sso` booleans -> `login_type` string field
  Run: `alembic upgrade head`
- `--lsf-threads` renamed to `--lsf-max-threads`

## For Open-Source Users

No breaking changes. The default behavior is unchanged.
New features available: LDAP/SAML auth, LSF/celery runners, multiple
image servers -- all opt-in via ENV vars.

Optional site settings for the backend:
- `GITLAB_HOST`: also the fallback for git links in the UI (default: https://gitlab.com)
- `QABOARD_SUPPORT_URL`: where users report bugs, can be a `mailto:` (default: GitHub issues)

Optional site settings for the CLI (env vars, or defaults from a site package):
- `QABOARD_UPGRADE_COMMAND`, `QABOARD_LATEST_VERSION_URL`: how we check for and suggest updates (default: PyPI)
- `QABOARD_IDB_BACKLOG_DIR` (SIRC only)

All Dockerfiles now build cleanly with no build args (proxy/cert blocks
are skipped when args are empty).
