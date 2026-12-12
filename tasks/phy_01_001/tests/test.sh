#!/bin/sh
set -eu
exec python /tests/score.py /reference/events.csv /app/output /logs/verifier
