#!/bin/sh
# Container start: seed the data volume once, then run the app (or whatever command was given).
set -e
python scripts/docker_seed.py
exec "$@"
