#!/bin/sh
exec mike api --service knowledge_bank --host 0.0.0.0 --port "${PORT:-8000}"
