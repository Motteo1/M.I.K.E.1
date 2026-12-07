#!/bin/sh
# M.I.K.E. n8n entrypoint — stage §4.8 file secrets, then start n8n.
#
# The gateway only accepts n8n's automation calls with the X-Mike-Automation
# header, whose value comes from the `mike_automation_token` Docker secret.
# n8n has no file-secret loader for arbitrary variables (only DB_*), and its
# expressions read the process environment (`$env.MIKE_AUTOMATION_TOKEN`), so
# this init runs as root, reads the mounted 0600 files, exports them, and drops
# to the image's unprivileged `node` user via su-exec before the official
# entrypoint starts n8n.
set -eu

: "${N8N_USER_FOLDER:=/home/node/.n8n}"
export N8N_USER_FOLDER

secret() {
	file="/run/secrets/$1"
	if [ -s "${file}" ]; then
		tr -d '\r\n' < "${file}"
	fi
}

if [ -z "${N8N_ENCRYPTION_KEY:-}" ]; then
	N8N_ENCRYPTION_KEY="$(secret n8n_encryption_key)"
	export N8N_ENCRYPTION_KEY
fi

if [ -z "${MIKE_AUTOMATION_TOKEN:-}" ]; then
	MIKE_AUTOMATION_TOKEN="$(secret mike_automation_token)"  # secrets-scan: ok reads the mounted secret at runtime
	export MIKE_AUTOMATION_TOKEN
fi

if [ -z "${N8N_ENCRYPTION_KEY}" ] || [ -z "${MIKE_AUTOMATION_TOKEN}" ]; then
	echo "n8n entrypoint: missing required secret n8n_encryption_key or mike_automation_token" >&2
	exit 1
fi

# Fresh named volumes are root-owned; n8n runs as node.
chown -R node:node "${N8N_USER_FOLDER}" 2>/dev/null || true

# The base image (or a compose override) may supply CMD ["n8n"]. The official
# entrypoint already runs n8n, so forwarding that token verbatim would launch
# `n8n n8n`. Drop the bare marker and forward any real CLI arguments.
if [ "${1:-}" = "n8n" ]; then
	shift
fi

exec su-exec node tini -- /docker-entrypoint.sh "$@"
