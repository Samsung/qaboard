# services/nginx/CLAUDE.md
The proxy in front of the backend, the image server and the runs' files (`/s/`). It serves files itself, after asking the
backend who may read them.

- **The server block is written twice**: `conf.d/qaboard.conf` (compose) and `charts/qaboard/files/qaboard.conf` (Helm, a
  template). Change both. Sites write their own and include `snippets/`: what everyone needs goes in a snippet, where they get it.
  What a site must have in its own config: "nginx" in `website/docs/backend-admin/uploads-reference.mdx`.
- **Checks fail closed**: a snippet that asks the backend must refuse when it doesn't answer (`tests/test_nginx_snippets.py`).
- A new way to reach runs' files goes through the same check (`snippets/qaboard-files-auth.conf`).
- The development servers imitate this without nginx: `tests/scripts/dev.py` (`proxy_route`), `docs-media/demo/local-stack/fileserver.py`.
- Tests: `uv run green tests.test_nginx_snippets tests.test_nginx_files tests.test_nginx_bucket_tls` at the repo root. They run
  the real nginx, and are skipped without it: `apt-get install -y nginx`.
