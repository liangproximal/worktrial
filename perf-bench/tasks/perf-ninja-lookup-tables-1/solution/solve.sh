#!/bin/bash
set -euo pipefail
for f in /solution/optimized/*; do
  [[ -e "$f" ]] || continue
  name=$(basename "$f")
  cp "$f" "/app/lab/$name"
  echo "installed $name"
done
echo "Oracle solution installed."
