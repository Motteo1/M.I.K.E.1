#!/bin/sh
exec mike keepalive --service builder_agent --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
