#!/bin/sh
exec mike keepalive --service task_service --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
