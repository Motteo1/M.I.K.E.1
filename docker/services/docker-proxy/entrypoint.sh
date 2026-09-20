#!/bin/sh
exec mike api --service docker_proxy --host 0.0.0.0 --port "${PORT:-8000}"
