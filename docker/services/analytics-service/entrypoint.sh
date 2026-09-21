#!/bin/sh
exec mike keepalive --service analytics_service --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
