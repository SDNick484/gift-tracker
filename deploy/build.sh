#!/bin/sh
# Build one release for ha-deploy's release mode (deploy/app.toml names this as `build`).
#
# ha-deploy runs it as the unprivileged deploy-build user, in a read-only export of the commit, with only PATH,
# HOME, HADEPLOY_OUT and HADEPLOY_SHA set. Everything the app needs to run goes into $HADEPLOY_OUT, which ha-deploy
# then installs as /opt/tracker/releases/<sha> and stamps with COMMIT (what /healthz reports). This script must
# not write COMMIT itself.
#
# There is no venv: the service runs Alpine's gunicorn and py3-* packages (apk_packages in deploy/app.toml), so a
# release is the app's own files and nothing else: every top-level *.py, static/, ops/ and requirements-mcp.txt,
# the same as installer/build.sh ships (tests/test_release.py compares them). The MCP service's venv is not part
# of a release: the installer builds it in /opt/tracker-mcp.
set -eu
: "${HADEPLOY_OUT:?run by ha-deploy, or set HADEPLOY_OUT to an empty directory}"
for f in *.py; do
  [ -f "$f" ] || { echo "No top-level *.py files found."; exit 1; }
  cp "$f" "$HADEPLOY_OUT/"
done
cp -R static ops requirements-mcp.txt "$HADEPLOY_OUT/"
