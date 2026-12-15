#!/bin/sh
set -eu
cd /app
exec python -m runbench.harbor_baseline.verify
