#!/usr/bin/env python3
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""
Deploys QA-Board with docker compose, with zero-downtime rolling updates of the backend.

Usage (from anywhere: compose runs in the root of this repository):
    deployments/deploy.py [--site-dir DIR] ENV_FILE up [--version VERSION] [--build]
    deployments/deploy.py ENV_FILE pull [--version VERSION]   # only download the images, ahead of `up`
    deployments/deploy.py ENV_FILE rollback
    deployments/deploy.py ENV_FILE status
    deployments/deploy.py ENV_FILE restore-db [DUMP|latest]
    deployments/deploy.py ENV_FILE seed-db [--source URL] [--days N]   # recent data only, e.g. for staging
    deployments/deploy.py ENV_FILE maintenance on [--message TEXT]|off   # the maintenance page, for every request
    deployments/deploy.py ENV_FILE compose ARGS...     # e.g. compose logs -f backend

ENV_FILE describes an environment, e.g. ../qaboard-site/mysite/production.env. It's a docker compose env file
that sets at least COMPOSE_FILE and COMPOSE_PROJECT_NAME. Variables from the shell take precedence.

The site directory holds one folder per site: its env files, compose overlay, nginx config, CLI package, site docs...
(deployments/example/ is one). It's --site-dir, else the shell's $QABOARD_SITE_DIR, else the folder
above ENV_FILE's when ENV_FILE is outside this repository (<site dir>/<site>/<env>.env), else ENV_FILE's
QABOARD_SITE_DIR, else deployments/.
Relative paths are from the root of this repository, like docker compose reads them. It's exported as an absolute
QABOARD_SITE_DIR, which the overlays use in their paths, e.g. ${QABOARD_SITE_DIR}/mysite/nginx.

Secrets stay in .env next to ENV_FILE ($QABOARD_DOTENV overrides it; without it, or for env files in this repository,
this repository's .env): the backend reads it (docker-compose.yml), and we pass the compose files the ones they need
(DOTENV_SECRETS), and the settings the proxy reads like the backend (DOTENV_PROXY).
The deployed versions, for `rollback` and `status`, are kept next to ENV_FILE too, in .deploy-state.<project>.json.

`up` does:
1. Pull the images for $QABOARD_VERSION (or build them with --build)
2. Run database migrations once. If they fail, nothing running is changed.
3. Update the infrastructure services (db, redis, proxy...). They are only recreated if their config/image changed.
4. Rolling update of the backend: start the new replicas next to the old ones, wait until they are healthy,
   point nginx at them, wait until the old ones answered the requests they received, then stop them gracefully.
   If the new replicas are not healthy, they are removed and the old ones keep serving.
5. Update the frontend/docs bundles (old bundles are kept, so clients with an old version keep working)
6. Record the version for `rollback`/`status`, remove old images to keep the disk from filling up: those of versions
   deployed before the last few, and of older ones that were pulled or built but never deployed (a failed deploy...).

`pull` does the slow part of step 1 while the previous version serves and e.g. CI tests the new one on staging: `up` then
finds the images. Nothing that runs changes. When CI builds on a host it deploys to, it also tells deploy.py which
images are there, to remove them if their version is never deployed.

No dependencies: runs with `python3` or `uv run`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
# Bundles copied to volumes by one-shot containers, updated after the backend
STATIC_SERVICES = ["frontend", "website"]
# Where the proxy reads its configuration: compose mounts services/nginx there, over the image's copy
PROXY_CONFIG_DIR = "/tmp/etc/nginx"
KEEP_IMAGES = 3  # versions kept locally for fast rollbacks
KEEP_FETCHED = 100  # versions we remember to have pulled or built, to remove their images if they're never deployed
DRAIN_SECONDS = 5  # after switching nginx to the new replicas, before stopping the old ones
DRAIN_TIMEOUT = 60  # then at most this long, until the old replicas answered all the requests they received
UWSGI_PORT = 3000  # the backend's uwsgi socket, where nginx sends the requests (backend/uwsgi.ini)
# While it has a file named "on", nginx answers every request with the maintenance page, with message.json (a JSON
# string) on it (services/nginx/snippets/qaboard-errors.conf). The "maintenance" volume of docker-compose.yml
MAINTENANCE_DIR = "/etc/qaboard/maintenance"
# Secrets that the compose files read with ${...}, kept in .env. `docker compose` reads .env by itself, but not when it's
# given --env-file: we pass them on, unless the shell or ENV_FILE sets them.
DOTENV_SECRETS = ["QABOARD_DB_PASSWORD", "QABOARD_RABBITMQ_USER", "QABOARD_RABBITMQ_PASSWORD", "FLOWER_BASIC_AUTH",
                  "PGADMIN_DEFAULT_EMAIL", "PGADMIN_DEFAULT_PASSWORD", "QABOARD_IMAGE_SERVER_SECRET",
                  "QABOARD_REDIS_PASSWORD"]
# Not secrets, but often in .env with the backend's other settings: the proxy reads them too (services/nginx/limits.sh,
# files-host.sh)
DOTENV_PROXY = ["QABOARD_TRUSTED_PROXY_HOPS", "QABOARD_FILES_REQUESTS_PER_SECOND", "QABOARD_FILES_REQUESTS_BURST",
                "QABOARD_FILES_CONNECTIONS", "QABOARD_FILES_BYTES_PER_SECOND", "QABOARD_FILES_THROTTLE_AFTER",
                "QABOARD_FILES_URL", "QABOARD_URL"]


def log(msg: str) -> None:
    print(f"\033[1m[deploy {datetime.now():%H:%M:%S}] {msg}\033[0m", flush=True)


def die(msg: str) -> None:
    print(f"\033[31m[deploy] ERROR: {msg}\033[0m", file=sys.stderr, flush=True)
    sys.exit(1)


def log_slow(command: str, start: float) -> None:
    """What a deploy waits for: on a slow host it's rarely what you'd guess"""
    if time.time() - start >= 5:
        log(f"`{command}` took {time.time() - start:.0f}s")


def is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.relative_to(other)
        return True
    except ValueError:
        return False


def from_root(path: str) -> Path:
    # ${QABOARD_SITE_DIR:-../site}: the value the env file gives when the shell doesn't set it
    path = re.sub(r"^\$\{[A-Z_]+:-(.*)\}$", r"\1", path)
    return (ROOT / os.path.expanduser(path)).resolve()


def site_dir_of(env_file: Path, settings: Dict[str, str], site_dir: Optional[str] = None) -> Path:
    """Where the sites' folders are: see the docstring at the top"""
    explicit = site_dir or os.environ.get("QABOARD_SITE_DIR")
    if explicit:
        return from_root(explicit)
    # The env file is in its site's folder: wherever the site directory is cloned, that's it
    if not is_relative_to(env_file, ROOT):
        return env_file.parent.parent
    if settings.get("QABOARD_SITE_DIR"):
        return from_root(settings["QABOARD_SITE_DIR"])
    return ROOT / "deployments"


def dotenv_of(env_file: Path, settings: Dict[str, str]) -> Optional[Path]:
    """
    The secrets' .env: $QABOARD_DOTENV, else next to the env file, else this repository's (where it used to be).
    For env files in this repository, its .env comes first, as it always did.
    """
    explicit = os.environ.get("QABOARD_DOTENV") or settings.get("QABOARD_DOTENV")
    if explicit:
        return from_root(explicit)
    candidates = [env_file.parent / ".env", ROOT / ".env"]
    if is_relative_to(env_file, ROOT):
        candidates.reverse()
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def read_env_file(path: Path) -> Dict[str, str]:
    """Minimal parser for docker compose env files (KEY=VALUE, comments, optional quotes)."""
    env = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env[key] = value
    return env


class Deployment:
    def __init__(self, env_file: str, version: Optional[str] = None, site_dir: Optional[str] = None):
        self.env_file = Path(env_file).resolve()
        if not self.env_file.exists():
            die(f"{env_file} does not exist")
        file_env = read_env_file(self.env_file)
        # Like docker compose: the shell's environment takes precedence over the env file
        self.settings = {**file_env, **{k: os.environ[k] for k in file_env if k in os.environ}}
        self.project = self.settings.get("COMPOSE_PROJECT_NAME") or die(f"Set COMPOSE_PROJECT_NAME in {env_file}")
        self.site_dir = site_dir_of(self.env_file, self.settings, site_dir)
        if not self.site_dir.is_dir():
            die(f"The site directory {self.site_dir} does not exist: clone your site's repository there, "
                "or pass --site-dir (see website/docs/backend-admin/site-directory.mdx)")
        self.state_path = self.env_file.parent / f".deploy-state.{self.project}.json"
        self.state = self.read_state()
        self.version = version or os.environ.get("QABOARD_VERSION") or self.deployed_version()
        # The overlays' paths: ${QABOARD_SITE_DIR}/<site>/...
        self.env = {**os.environ, "QABOARD_SITE_DIR": str(self.site_dir)}
        self.dotenv = dotenv_of(self.env_file, self.settings)
        if self.dotenv and not self.dotenv.is_file():
            die(f"QABOARD_DOTENV is {self.dotenv}, which does not exist")
        if self.dotenv:
            # docker-compose.yml gives it to the backend
            self.env["QABOARD_DOTENV"] = str(self.dotenv)
            if self.dotenv == ROOT / ".env" and not is_relative_to(self.env_file, ROOT):
                log(f"The secrets are read from {self.dotenv}: move them next to the env file, to {self.env_file.parent / '.env'}")
            secrets = read_env_file(self.dotenv)
            for key in DOTENV_SECRETS + DOTENV_PROXY:
                if key in secrets and key not in self.env and key not in file_env:
                    self.env[key] = secrets[key]
        if self.version:
            self.env["QABOARD_VERSION"] = self.version
        else:
            self.env.pop("QABOARD_VERSION", None)

    def read_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text())
        # It used to be in the repository's root, or next to the site's env files in deployments/<site>/: read from
        # there, written next to the env file from now on
        for legacy in (ROOT / self.state_path.name, ROOT / "deployments" / self.env_file.parent.name / self.state_path.name):
            if legacy.exists():
                log(f"Reading the deployed versions from {legacy}: from now on they are kept in {self.state_path}")
                return json.loads(legacy.read_text())
        return {"history": []}

    def write_state(self) -> None:
        # Whole or not at all: `pull` can run during a deploy
        tmp = self.state_path.with_name(f"{self.state_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.state_path)

    # --- helpers ---
    def compose_cmd(self, *args: str) -> List[str]:
        return ["docker", "compose", "--project-directory", str(ROOT), "--env-file", str(self.env_file), *args]

    def compose(self, *args: str, check=True, capture=False) -> subprocess.CompletedProcess:
        cmd = self.compose_cmd(*args)
        if not capture:
            # Don't print passwords from database URLs in CI logs
            shown = re.sub(r"://([^:/@\s]+):[^@\s]+@", r"://\1:***@", " ".join(shlex.quote(a) for a in args))
            print("+ docker compose " + shown, flush=True)
        start = time.time()
        r = subprocess.run(cmd, cwd=ROOT, env=self.env, text=True, capture_output=capture)
        log_slow(f"docker compose {args[0]}", start)
        if check and r.returncode:
            die(f"`docker compose {' '.join(args)}` failed{': ' + r.stderr.strip() if capture else ''}")
        return r

    def docker(self, *args: str, check=True) -> str:
        start = time.time()
        r = subprocess.run(["docker", *args], text=True, capture_output=True)
        log_slow(f"docker {args[0]}", start)
        if check and r.returncode:
            die(f"`docker {' '.join(args)}` failed: {r.stderr.strip()}")
        return r.stdout.strip()

    def image_exists(self, image: str) -> bool:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0

    def config(self) -> dict:
        out = self.compose("config", "--format", "json", capture=True).stdout
        return json.loads(out)

    def containers(self, service: str, all_states=True) -> List[str]:
        args = ["ps", "-q", "--filter", f"label=com.docker.compose.project={self.project}",
                "--filter", f"label=com.docker.compose.service={service}"]
        if all_states:
            args.insert(1, "-a")
        return self.docker(*args).split()

    def health(self, container: str) -> str:
        return self.docker("inspect", "-f", "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", container)

    def deployed_version(self) -> Optional[str]:
        return self.state.get("current")

    def proxy_running(self, services: List[str]) -> bool:
        return "proxy" in services and bool(self.containers("proxy", all_states=False))

    def switch_proxy(self, services: List[str], containers: List[str]) -> bool:
        """
        Applies nginx config changes, and points nginx at specific backend containers. Returns whether it was switched.
        Old replicas must stop receiving new requests *before* they are stopped: during a graceful shutdown
        uwsgi still accepts connections but never answers them, and nginx can't retry non-idempotent requests.
        """
        if not self.proxy_running(services):
            return False
        ips = [self.docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", c).split()[0] for c in containers]
        servers = " ".join(f"server {ip}:{UWSGI_PORT} max_fails=1 fail_timeout=5s;" for ip in ips)
        r = self.compose("exec", "-T", "proxy", "sh", "/tmp/etc/nginx/configure.sh", "--reload", servers, check=False)
        if r.returncode == 0:
            return True
        if r.returncode == 2:
            log("The nginx configuration is valid but nginx couldn't reload: restarting the proxy")
            self.compose("restart", "proxy")
            self.wait_proxy()
        else:
            log("WARNING: the new nginx configuration is invalid (see above)")
        # With the configuration it has, then
        r = self.compose("exec", "-T", "proxy", "sh", "-c",
                         'printf "%s\\n" "$1" > /etc/nginx/upstreams/backend.conf && nginx -t -q && kill -HUP "$(cat /tmp/nginx.pid)"',
                         "_", servers, check=False)
        if r.returncode:
            log("WARNING: could not point nginx at the new replicas: requests to the old ones may fail while they stop")
        return r.returncode == 0

    def busy(self, container: str) -> bool:
        """Whether a backend replica has requests to answer: connections from nginx on its uwsgi port, being answered or queued"""
        r = subprocess.run(["docker", "exec", container, "cat", "/proc/net/tcp", "/proc/net/tcp6"], capture_output=True, text=True)
        # Fields: sl local_address rem_address st... (`man 5 proc`). States: 01 ESTABLISHED, 03 SYN_RECV
        return any(f[1].endswith(f":{UWSGI_PORT:04X}") and f[3] in ("01", "03")
                   for f in (line.split() for line in r.stdout.splitlines()) if len(f) > 3)

    def reconfigure_proxy(self, services: List[str]) -> bool:
        """
        Applies nginx config changes, and points nginx at the "backend" DNS name (all running replicas).
        Returns whether there is a proxy to configure.
        """
        if not self.proxy_running(services):
            return False
        r = self.compose("exec", "-T", "proxy", "sh", "/tmp/etc/nginx/configure.sh", "--reload", check=False)
        if r.returncode == 0:
            return True
        if r.returncode == 2:
            log("The nginx configuration is valid but nginx couldn't reload: restarting the proxy")
            self.compose("restart", "proxy")
            self.wait_proxy()
            return True
        # Invalid configuration: restarting nginx would take everything down. It keeps the previous configuration,
        # but must still re-resolve the backend replicas.
        self.compose("exec", "-T", "proxy", "nginx", "-s", "reload", check=False)
        die("The new nginx configuration is invalid (see above): nginx still runs with the previous one.")

    def same_image(self, running: str, new: str, service: dict) -> bool:
        """
        Whether the containers of both images would be the same. The proxy's image ends with a copy of its configuration
        (services/nginx/Dockerfile), for Kubernetes: any change there makes another image. Compose mounts the folder
        over that copy, and nginx reloads it: recreating the proxy would only make requests fail for a few seconds.
        """
        if running == new:
            return True
        if not any(v.get("target") == PROXY_CONFIG_DIR for v in service.get("volumes") or []):
            return False
        images = [json.loads(self.docker("image", "inspect", "-f", "{{json .}}", i, check=False) or "null") for i in (running, new)]
        if not all(images):
            return False
        before, after = ((i["RootFS"]["Layers"][:-1], {**i["Config"], "Labels": None, "Image": None}) for i in images)
        return before == after

    def only_tag_changed(self, service: str, config: dict) -> bool:
        """
        Every version has its own image tags, so compose would recreate e.g. nginx at every deploy, causing a short downtime.
        We don't if the image is the same and nothing else changed.
        """
        running = self.containers(service, all_states=False)
        image = config["services"][service].get("image", "")
        if len(running) != 1 or not self.version or not image.endswith(f"-{self.version}"):
            return False
        running_image, running_id, running_hash = self.docker(
            "inspect", "-f", '{{.Config.Image}} {{.Image}} {{index .Config.Labels "com.docker.compose.config-hash"}}', running[0]).split()
        new_id = self.docker("image", "inspect", "-f", "{{.Id}}", image, check=False)
        if not new_id or not self.same_image(running_id, new_id, config["services"][service]):
            return False
        prefix = image[: -len(self.version) - 1]  # repo:service
        env = {**self.env}
        if running_image.startswith(f"{prefix}-"):
            env["QABOARD_VERSION"] = running_image[len(prefix) + 1:]
        elif running_image == prefix:
            env.pop("QABOARD_VERSION", None)
        else:
            return False
        r = subprocess.run(self.compose_cmd("config", "--hash", service), cwd=ROOT, env=env, text=True, capture_output=True)
        return r.returncode == 0 and r.stdout.split()[-1:] == [running_hash]

    def up_services(self, services: List[str], config: dict, *flags: str) -> List[str]:
        """Returns the services that were (re)created if they changed."""
        todo = [s for s in services if not self.only_tag_changed(s, config)]
        skipped = sorted(set(services) - set(todo))
        if skipped:
            log(f"Unchanged, not recreated: {' '.join(skipped)}")
        if todo:
            self.compose("up", "-d", "--no-deps", "--no-build", *flags, *todo)
        return todo

    def run_hook(self) -> None:
        # e.g. make sure autofs mounts are mounted before we bind them in containers. It runs in the repository's root,
        # with QABOARD_SITE_DIR set: "$QABOARD_SITE_DIR/mysite/before-up.py"
        hook = self.settings.get("QABOARD_DEPLOY_PRE_HOOK")
        if hook:
            log(f"Running pre-deploy hook: {hook}")
            subprocess.run(hook, shell=True, cwd=ROOT, env=self.env, check=True)

    # --- images ---
    def our_services(self, config: dict) -> List[str]:
        """The services that run images we build: the others' (postgres...) are upstream's"""
        built = [name for name, s in config["services"].items() if s.get("build")]
        built_images = {config["services"][name]["image"] for name in built}
        return [name for name, s in config["services"].items() if name in built or s.get("image") in built_images]

    def record_fetched(self) -> None:
        """Before the images come: a deploy that fails, or never happens, must not leave them on the disk forever"""
        if not self.version:
            return
        self.state = self.read_state()
        fetched = [v for v in self.state.get("fetched", []) if v != self.version]
        self.state["fetched"] = [*fetched, self.version][-KEEP_FETCHED:]
        self.write_state()

    def pull_images(self, config: dict, ours: List[str]) -> None:
        # We only pull our images, so that a new upstream release of e.g. postgres doesn't restart the database.
        # Versioned tags never change: no need to contact the registry if we have them (e.g. fast rollbacks)
        # (like `pull --policy missing`, which older docker compose versions don't have)
        to_pull = [s for s in ours if not (self.version and self.image_exists(config["services"][s]["image"]))]
        if to_pull:
            self.compose("pull", *to_pull)

    def check_images(self, config: dict, ours: List[str]) -> None:
        """Without its image, `docker compose run` would start to build it here, and fail much later for another reason"""
        missing = sorted({config["services"][s]["image"] for s in ours if not self.image_exists(config["services"][s]["image"])})
        if missing:
            die(f"These images aren't on this host: {', '.join(missing)}. Were they built and pushed? "
                "Is the disk full (`docker system df`)? Nothing running was changed.")

    def pull(self) -> None:
        if not self.version:
            die("Which version? Pass --version, or set $QABOARD_VERSION")
        log(f"Pulling the images of {self.project} version={self.version}")
        config = self.config()
        ours = self.our_services(config)
        self.record_fetched()
        self.pull_images(config, ours)
        self.check_images(config, ours)
        log(f"✅ The images of {self.version} are ready to deploy")

    # --- deploy ---
    def up(self, build: bool = False, pull: bool = True, init: bool = False) -> None:
        log(f"Deploying {self.project} version={self.version or '(untagged)'} with {self.env_file}")
        config = self.config()
        existing = self.docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}") or \
                   self.docker("volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={self.project}")
        if not existing and not init:
            die(f"There are no containers or volumes for the compose project '{self.project}'. "
                "If COMPOSE_PROJECT_NAME is wrong we would start with an empty database! "
                "Check `docker compose ls`. If this really is a new deployment, pass --init.")
        services = list(config["services"])
        backend = config["services"].get("backend")
        if not backend:
            die("No backend service in the compose configuration")
        replicas = int(self.settings.get("QABOARD_BACKEND_REPLICAS") or (backend.get("deploy") or {}).get("replicas") or 1)
        self.run_hook()

        # 1. Images
        ours = self.our_services(config)
        self.record_fetched()
        if build:
            self.compose("build", *[name for name in ours if config["services"][name].get("build")])
        elif pull:
            self.pull_images(config, ours)
        self.check_images(config, ours)

        # 2. Migrations
        if "db" in services:
            self.compose("up", "-d", "--no-build", "--no-recreate", "db")
        log("Applying database migrations")
        self.compose("run", "--rm", "--no-deps", "--pull", "never", "backend", "bash", "-c",
                     './wait-for-it.sh "${QABOARD_DB_HOST:-db}:${QABOARD_DB_PORT:-5432}" -t 120 -- /qaboard/backend/migrate.sh')

        # 3. Infrastructure (only recreated if they changed)
        infra = [s for s in services if s not in ("backend", "proxy", *STATIC_SERVICES)]
        if infra:
            self.up_services(infra, config, "--remove-orphans")

        # 4. Backend
        configured = self.rolling_update("backend", replicas, services)

        # 5. Static bundles, then the proxy (after the backend: nginx doesn't start if "backend" can't be resolved). Alone:
        # when it's recreated nothing answers until it's back, it must not wait for the others
        static = [s for s in STATIC_SERVICES if s in services]
        if static:
            self.up_services(static, config)
        if "proxy" in services:
            before, start = self.containers("proxy", all_states=False), time.time()
            if self.up_services(["proxy"], config):
                self.wait_proxy()
                if before and before != self.containers("proxy", all_states=False):
                    log(f"The proxy was recreated, its image or settings changed: requests failed for up to {time.time() - start:.0f}s")
            elif not configured:
                self.reconfigure_proxy(services)  # neither recreated nor reloaded yet: apply nginx config changes

        # 6. Bookkeeping. Read again: `pull` may have recorded the next version meanwhile
        self.state = self.read_state()
        if self.version and self.version != self.state.get("current"):
            if self.state.get("current"):
                self.state["previous"] = self.state["current"]
            self.state["current"] = self.version
        self.state["history"] = (self.state.get("history", []) + [{
            "version": self.version,
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "by": os.environ.get("GITLAB_USER_LOGIN") or os.environ.get("USER"),
            "pipeline": os.environ.get("CI_PIPELINE_URL"),
        }])[-50:]
        self.write_state()
        self.cleanup_images(config, ours)
        log(f"✅ Deployed {self.project} {self.version or ''}")

    def rolling_update(self, service: str, replicas: int, services: List[str]) -> bool:
        """Returns whether the proxy got its new configuration on the way"""
        for c in self.containers(service):
            if self.health(c).startswith(("exited", "dead", "created")):
                self.docker("rm", "-f", c)
        old = self.containers(service)

        image = self.config()["services"][service]["image"]
        image_id = self.docker("image", "inspect", "-f", "{{.Id}}", image, check=False)
        config_hash = self.compose("config", "--hash", service, capture=True).stdout.split()[-1]
        up_to_date = [c for c in old if self.docker("inspect", "-f", '{{.Image}} {{index .Config.Labels "com.docker.compose.config-hash"}}', c) == f"{image_id} {config_hash}"]
        if old and len(up_to_date) == len(old) == replicas:
            log(f"{service} is up to date ({replicas} replicas)")
            return False

        log(f"Starting {replicas} new {service} replicas next to the {len(old)} running")
        self.compose("up", "-d", "--no-deps", "--no-build", "--no-recreate", "--scale", f"{service}={len(old) + replicas}", service)
        new = [c for c in self.containers(service) if c not in old]
        if not self.wait_healthy(new):
            for c in new:
                # Not self.docker(): containers log to stderr, which it doesn't print
                log(f"Last logs of {c}:")
                subprocess.run(["docker", "logs", "--tail", "80", c])
                # Why docker thinks it's unhealthy: the output of the last healthchecks
                checks = json.loads(self.docker("inspect", "-f", "{{json .State.Health}}", c, check=False) or "null")
                for check in (checks or {}).get("Log", [])[-3:]:
                    log(f"Healthcheck at {check.get('Start', '')[:19]}: exit code {check.get('ExitCode')}")
                    print(check.get("Output", "").strip())
            log(f"New {service} replicas are not healthy, removing them. The previous version is still serving.")
            self.docker("rm", "-f", *new)
            die(f"{service} failed its healthcheck")

        if old:
            switched = self.switch_proxy(services, new)  # new requests only go to the new replicas
            # nginx's reload is asynchronous: its old workers can still send requests they accepted to the old replicas
            time.sleep(DRAIN_SECONDS)
            # uwsgi's graceful shutdown only finishes the requests its workers accepted: those still queued are reset (502),
            # and they can wait there for seconds, e.g. while a replica's workers restart (max-worker-lifetime)
            deadline = time.time() + DRAIN_TIMEOUT
            while switched and any(self.busy(c) for c in old):
                if time.time() > deadline:
                    log(f"WARNING: the old {service} replicas still have requests to answer after {DRAIN_TIMEOUT}s")
                    break
                time.sleep(0.5)
            log(f"Stopping the {len(old)} old {service} replicas (they finish in-flight requests)")
            self.docker("stop", "-t", "60", *old)
            self.docker("rm", *old)
        return self.reconfigure_proxy(services)  # back to the "backend" DNS name, that now resolves to the new replicas

    def wait_proxy(self, timeout: int = 30) -> None:
        """A new proxy container takes a moment before nginx serves requests."""
        start = time.time()
        while time.time() - start < timeout:
            r = self.compose("exec", "-T", "proxy", "sh", "-c", "test -s /tmp/nginx.pid", check=False, capture=True)
            if r.returncode == 0:
                time.sleep(1)
                return
            time.sleep(1)
        log("WARNING: nginx doesn't seem to have started, check: docker compose logs proxy")

    def wait_healthy(self, containers: List[str], timeout: int = 300) -> bool:
        log(f"Waiting for {len(containers)} containers to be healthy (timeout {timeout}s)")
        start = time.time()
        while time.time() - start < timeout:
            states = [self.health(c) for c in containers]
            if all(s in ("running healthy", "running none") for s in states):
                log(f"Healthy after {time.time() - start:.0f}s")
                return True
            if any(not s.startswith("running") or s.endswith("unhealthy") for s in states):
                log(f"Unhealthy: {states}")
                return False
            time.sleep(2)
        log("Timeout")
        return False

    def cleanup_images(self, config: dict, ours: List[str]) -> None:
        """
        Every version has its own tags: remove the images of versions we deployed in the past,
        so we don't fill the disk. We keep the last few for fast rollbacks. Also those we fetched before this version and
        never deployed (what's fetched after it may be deployed next), and never versions we know nothing about.
        """
        history = [h["version"] for h in self.state.get("history", []) if h.get("version")]
        keep = set(history[-KEEP_IMAGES:])
        fetched = self.state.get("fetched", [])
        skipped = fetched[:fetched.index(self.version)] if self.version in fetched else []
        old_versions = {*history, *skipped} - keep
        if not self.version or not old_versions:
            return
        for name in ours:
            image = config["services"][name]["image"]  # repo:service-version
            repo, _, tag = image.rpartition(":")
            prefix = tag[: -len(self.version) - 1] if tag.endswith(f"-{self.version}") else None
            if not prefix:
                continue
            for line in self.docker("image", "ls", repo, "--format", "{{.Tag}}").splitlines():
                if line.startswith(f"{prefix}-") and line[len(prefix) + 1:] in old_versions:
                    # fails if a container still uses it, that's fine
                    self.docker("rmi", f"{repo}:{line}", check=False)

    # --- other commands ---
    def rollback(self, pull: bool = True) -> None:
        previous = self.state.get("previous")
        if not previous:
            die("No previous version recorded")
        log(f"Rolling back from {self.state.get('current')} to {previous}")
        self.version = previous
        self.env["QABOARD_VERSION"] = previous
        self.up(pull=pull)

    def status(self) -> None:
        print(f"Project:  {self.project}")
        print(f"Current:  {self.state.get('current')}")
        print(f"Previous: {self.state.get('previous')}")
        if self.containers("proxy", all_states=False):
            on = self.compose("exec", "-T", "proxy", "test", "-e", f"{MAINTENANCE_DIR}/on", check=False, capture=True).returncode == 0
            print(f"Maintenance page: {'ON, every request gets it (`maintenance off` turns it off)' if on else 'off'}")
        for h in self.state.get("history", [])[-5:]:
            print(f"  {h['date']}  {h['version']}  {h.get('by') or ''}  {h.get('pipeline') or ''}")
        self.compose("ps", "-a")

    def maintenance(self, on: bool, message: Optional[str] = None) -> None:
        """
        Turns the maintenance page on or off: nginx answers every request with it (503), users and `qa` see why and
        come back later. Only the proxy needs to run: stop the others meanwhile, e.g. to work on the database.
        """
        if not self.containers("proxy", all_states=False):
            die("The proxy isn't running: start it first, e.g. `compose up -d --no-deps proxy`")
        if on:
            # the message first, so that the page shows it from the start
            script = (f'mkdir -p {MAINTENANCE_DIR} && cd {MAINTENANCE_DIR} && rm -f message.json && '
                      'if [ -n "$1" ]; then printf "%s\\n" "$1" > message.json; fi && touch on')
            self.compose("exec", "-T", "proxy", "sh", "-c", script, "_", json.dumps(message) if message else "")
            log("The maintenance page is on: every request gets it, until `maintenance off`")
        else:
            self.compose("exec", "-T", "proxy", "rm", "-f", f"{MAINTENANCE_DIR}/on", f"{MAINTENANCE_DIR}/message.json")
            log("The maintenance page is off")

    def seed_db(self, source: Optional[str], days: Optional[int]) -> None:
        """Replaces the database with the recent data of another one (e.g. staging from production), see services/db/seed"""
        source = source or self.settings.get("QABOARD_SEED_SOURCE") or die("Set QABOARD_SEED_SOURCE or pass --source")
        days = days or int(self.settings.get("QABOARD_SEED_DAYS") or 30)
        log(f"Seeding the database with the last {days} days of data: the backend is stopped meanwhile")
        users = [s for s in ("backend", "flower", "cron-backup-db") if s in self.config()["services"]]
        self.compose("stop", *users)
        try:
            self.compose("exec", "-T", "db", "sh", "/opt/seed", source, str(days))
        finally:
            self.compose("up", "-d", "--no-deps", "--no-build", *users)
            self.reconfigure_proxy(list(self.config()["services"]))

    def restore_db(self, dump: str) -> None:
        if dump == "latest":
            dump = self.compose("exec", "-T", "db", "sh", "-c", "ls -t /backups/*.dump | head -1", capture=True).stdout.strip()
            if not dump:
                die("No backups found in /backups")
        elif not dump.startswith("/"):
            dump = f"/backups/{dump}"
        log(f"Restoring {dump}: the backend is stopped meanwhile")
        users = [s for s in ("backend", "flower", "cron-backup-db") if s in self.config()["services"]]
        self.compose("stop", *users)
        try:
            self.compose("exec", "-T", "db", "/opt/restore", dump)
        finally:
            self.compose("up", "-d", "--no-deps", *users)
            self.reconfigure_proxy(list(self.config()["services"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site-dir", help="the folder with the sites' folders (default: $QABOARD_SITE_DIR, else the "
                        "folder above ENV_FILE's when it's outside this repository, else deployments/)")
    parser.add_argument("env_file", help="e.g. ../qaboard-site/mysite/production.env")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up", help="deploy a version")
    up.add_argument("--version", help="image version (default: $QABOARD_VERSION, else the deployed version)")
    up.add_argument("--build", action="store_true", help="build the images instead of pulling them")
    up.add_argument("--no-pull", action="store_true", help="use the local images")
    up.add_argument("--init", action="store_true", help="allow deploying a new environment (empty database)")
    pull = sub.add_parser("pull", help="only download the images of a version, so that `up` finds them: nothing running changes")
    pull.add_argument("--version", help="image version (default: $QABOARD_VERSION, else the deployed version)")
    rollback = sub.add_parser("rollback", help="redeploy the previous version")
    rollback.add_argument("--no-pull", action="store_true", help="use the local images")
    sub.add_parser("status", help="show the deployed version and containers")
    restore = sub.add_parser("restore-db", help="restore a database backup (from /backups in the db container)")
    restore.add_argument("dump", nargs="?", default="latest")
    seed = sub.add_parser("seed-db", help="replace the database with recent data from another one (e.g. staging from production)")
    seed.add_argument("--source", help="postgresql://user:password@host:port/database (default: $QABOARD_SEED_SOURCE)")
    seed.add_argument("--days", type=int, help="keep the commits of the last N days (default: $QABOARD_SEED_DAYS or 30)")
    maintenance = sub.add_parser("maintenance", help="turn the maintenance page on or off: nginx answers every request with it (503)")
    maintenance.add_argument("state", choices=["on", "off"])
    maintenance.add_argument("--message", help='shown on the page, and to `qa` and other programs, e.g. "Back at 14:00 UTC"')
    compose = sub.add_parser("compose", help="run docker compose for this environment and version")
    compose.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    deployment = Deployment(args.env_file, version=getattr(args, "version", None), site_dir=args.site_dir)
    if args.command == "up":
        deployment.up(build=args.build, pull=not args.no_pull, init=args.init)
    elif args.command == "pull":
        deployment.pull()
    elif args.command == "rollback":
        deployment.rollback(pull=not args.no_pull)
    elif args.command == "status":
        deployment.status()
    elif args.command == "seed-db":
        deployment.seed_db(args.source, args.days)
    elif args.command == "restore-db":
        deployment.restore_db(args.dump)
    elif args.command == "maintenance":
        if args.message and args.state == "off":
            parser.error("--message goes with `maintenance on`")
        deployment.maintenance(args.state == "on", args.message)
    elif args.command == "compose":
        sys.exit(deployment.compose(*args.args, check=False).returncode)


if __name__ == "__main__":
    main()
