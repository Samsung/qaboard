#!/usr/bin/env bash
# Installs Playwright's Chromium, for CI's tests in a browser. The arguments are the Playwright to install it with:
#   .github/scripts/install_chromium.sh npx playwright
#   .github/scripts/install_chromium.sh uvx --from playwright==1.56.0 playwright
# Not `playwright install --with-deps`: GitHub's runners have the libraries Chromium needs, it only got more fonts from
# Ubuntu's mirror, which once took 18 minutes. If a library is missing (another image), it does install them.
set -euo pipefail
"$@" install chromium

missing=""
found=0
for browser in "${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"/chromium*/*/{chrome,headless_shell,chrome-headless-shell}; do
  [ -x "$browser" ] || continue
  found=1
  missing+=$(ldd "$browser" | grep "not found" || true)
done
if [ "$found" = 0 ] || [ -n "$missing" ]; then
  echo "Installing Chromium's system packages: ${missing:-no browser found to check}"
  "$@" install-deps chromium
fi
