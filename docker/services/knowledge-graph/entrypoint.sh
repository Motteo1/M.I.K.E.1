#!/bin/sh
exec mike keepalive --service knowledge_graph --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
