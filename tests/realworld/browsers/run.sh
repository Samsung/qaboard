#!/usr/bin/env bash
# QA-Board's web app in Chromium, Firefox and WebKit, Safari's engine: README.md
#   tests/realworld/browsers/run.sh                   # a server with a run per kind of file, opened in the three browsers
#   tests/realworld/browsers/run.sh --e2e             # the end-to-end tests (webapp/e2e) in the three browsers instead
#   --browsers firefox,webkit                   # some of them
#   --only videos                               # the checks whose name has this; with --e2e, the spec files
#   --shots DIR                                 # a screenshot of each check, side by side in DIR/index.html
#   --sound                                     # a sound device for Firefox: installs PulseAudio in the container
#   --keep                                      # leave the server up, to look around: prints how to stop it
# $QABOARD_DOCKER_ARGS: more arguments for `docker run`, e.g. for a proxy. $PORT: 4 ports from there are used (3450)
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
browsers=chromium,firefox,webkit only='' shots='' e2e='' sound='' keep=''
while [ $# -gt 0 ]; do
  case $1 in
    --browsers) browsers=$2; shift ;;
    --only) only=$2; shift ;;
    --shots) mkdir -p "$2"; shots=$(cd "$2" && pwd); shift ;;
    --e2e) e2e=1 ;;
    --sound) sound=1 ;;
    --keep) keep=1 ;;
    -h|--help) sed -n '2,11s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "Unknown option: $1 (--help)" >&2; exit 2 ;;
  esac
  shift
done
for tool in docker uv node npm curl; do command -v "$tool" >/dev/null || { echo "$tool is needed" >&2; exit 1; }; done
port=${PORT:-3450}
web=$((port + 2))
name=qaboard-browsers-$port
export QABOARD_DEV_DIR=${QABOARD_DEV_DIR:-$here/.state}

# The image's browsers are those of this version of Playwright: another one doesn't find them
version=$(node -p "require('$repo/webapp/package-lock.json').packages['node_modules/@playwright/test'].version")
image=mcr.microsoft.com/playwright:v$version-noble

cleanup() {
  status=$?
  docker rm -f "$name" >/dev/null 2>&1 || true
  if [ -n "$keep" ] && [ -z "$e2e" ]; then
    echo "Left up: http://localhost:$web (admin / qaboard-dev). To stop it: kill $preview; QABOARD_DEV_DIR=$QABOARD_DEV_DIR uv run tests/scripts/dev.py reset"
  else
    [ -z "${preview:-}" ] || kill "$preview" 2>/dev/null || true
    [ -n "$e2e" ] || (cd "$repo" && uv run -q tests/scripts/dev.py reset) >/dev/null 2>&1 || true
  fi
  exit $status
}
trap cleanup EXIT

[ -d "$repo/webapp/node_modules" ] || (cd "$repo/webapp" && npm ci --no-audit --no-fund)
echo "Building the web app..."
(cd "$repo/webapp" && npm run build --silent >/dev/null)

# Headless Firefox only has WebGL with a display: xvfb-run gives it one
in_browsers() {
  local start='exec xvfb-run -a "$@"'
  # shellcheck disable=SC2016 -- for the container's shell
  [ -z "$sound" ] || start='(apt-get update && apt-get install -y --no-install-recommends pulseaudio) >/dev/null
    pulseaudio --system --daemonize -n -L module-null-sink -L "module-native-protocol-unix auth-anonymous=1" 2>/dev/null
    export PULSE_SERVER=unix:/var/run/pulse/native; exec xvfb-run -a "$@"'
  # shellcheck disable=SC2086 -- several arguments
  docker run --rm --init --ipc=host --network host --name "$name" -v "$repo:$repo" ${shots:+-v "$shots:$shots"} -w "$repo/webapp" \
    -e E2E_BROWSERS="$browsers" -e E2E_PORT="$web" ${QABOARD_DOCKER_ARGS:-} "$image" bash -c "$start" -- "$@"
}

if [ -n "$e2e" ]; then
  # shellcheck disable=SC2086 -- several spec files
  in_browsers npx playwright test --workers="${WORKERS:-2}" $only
  exit
fi

echo "Starting a server..."
cd "$repo"
uv run -q tests/scripts/dev.py up --no-web --port "$port" >/dev/null
# the production build, as nginx serves it, with the API relayed to the server
(cd webapp && REACT_APP_QABOARD_HOST=http://localhost:$port exec node node_modules/vite/bin/vite.js preview --port "$web" --strictPort) >"$QABOARD_DEV_DIR/logs/preview.log" 2>&1 &
preview=$!
echo "Sending a run per kind of file..."
eval "$(uv run -q tests/scripts/dev.py env)"
shas=$(uv run -q "$here/gallery.py" --workdir "$QABOARD_DEV_DIR/gallery" 2>"$QABOARD_DEV_DIR/logs/gallery.log") || { tail -20 "$QABOARD_DEV_DIR/logs/gallery.log" >&2; exit 1; }
curl -sf -o /dev/null --retry 10 --retry-connrefused --noproxy '*' "http://localhost:$web/"
in_browsers node "$here/checks.mjs" --url "http://localhost:$web" --shas "$shas" --browsers "$browsers" --only "$only" ${shots:+--shots "$shots"}
