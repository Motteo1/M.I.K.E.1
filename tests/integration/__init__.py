"""P3-T02 integration suite: real service seams wired over ASGI HTTP + SQLite.

Docker-runtime paths (real PostgreSQL/Chroma containers) stay behind the
``docker`` marker and skip cleanly when no Docker runtime is available.
"""
