#!/bin/sh
exec mike api --service api_gateway --host 0.0.0.0 --port "${PORT:-8000}"
