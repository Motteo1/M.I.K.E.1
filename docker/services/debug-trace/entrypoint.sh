#!/bin/sh
exec mike api --service debug_trace --host 0.0.0.0 --port "${PORT:-8000}"
