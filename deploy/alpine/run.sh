#!/bin/sh
# Runs mcp-server-pixelcade with the settings in /etc/mcp-server-pixelcade/env.
# /usr/local/bin/mcp-server-pixelcade calls this as user mcp-pixelcade, so
#   mcp-server-pixelcade doctor
#   mcp-server-pixelcade call show_text text=HI
# work from any shell on this machine. With no arguments the CLI's default is
# `serve` over stdio, which is how a client could reach it over SSH later.
#
# A variable already in the caller's environment beats the file, so one-off
# overrides work as they do elsewhere:
#   PIXELCADE_URL=http://127.0.0.1:8090 mcp-server-pixelcade doctor   (a simulator)
set -eu
ENV_FILE="${MCP_PIXELCADE_ENV:-/etc/mcp-server-pixelcade/env}"
if [ -r "$ENV_FILE" ]; then
	caller=$(export -p)  # the caller's exports, quoted so the shell can re-read them
	set -a               # export every variable the file sets
	# shellcheck disable=SC1090
	. "$ENV_FILE"
	set +a
	eval "$caller"       # ...then put the caller's back on top
fi
# The venv beside this script: /opt/mcp-server-pixelcade/venv after install.sh, or the release's own
# under ha-deploy's release mode, where this is /opt/mcp-server-pixelcade/current/run.sh (a link
# to the running release, hence readlink). `python -m`, not the venv's mcp-server-pixelcade script:
# that script names the interpreter by the path the venv was built at, and a release is built in
# one place and run from another.
here=$(dirname "$(readlink -f "$0")")
exec "$here/venv/bin/python" -m pixelcade_mcp "$@"
