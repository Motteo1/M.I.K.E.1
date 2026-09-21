#!/bin/sh
exec mike keepalive --service agent_planner --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
