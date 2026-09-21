#!/bin/sh
exec mike api --service document_generator --host 0.0.0.0 --port "${PORT:-8000}"
