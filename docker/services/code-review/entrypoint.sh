#!/bin/sh
exec mike keepalive --service code_review --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
