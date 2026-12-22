#!/bin/sh
set -eu
cd -P -- "$(dirname -- "$0")"
if [ -x .venv/bin/python ]; then
    exec .venv/bin/python -I bootstrap.py "$@"
fi
for py in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$py" >/dev/null 2>&1 &&
        "$py" -I -c 'import sys; sys.exit(not (3,11) <= sys.version_info[:2] <= (3,13))' 2>/dev/null; then
        exec "$py" -I bootstrap.py "$@"
    fi
done
echo 'Iori Studio needs Python 3.11, 3.12 or 3.13. See docs/install.md.' >&2
exit 1
