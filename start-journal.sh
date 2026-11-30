#!/bin/sh
set -eu

if ! python3 -c 'import sqlite3, sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    printf '%s\n' '启动工作手记需要 Python 3.9 或更高版本，以及 sqlite3 标准库模块。' >&2
    exit 1
fi

launcher=$(readlink -f -- "$0")
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    set -- --open "$@"
fi
exec python3 -B "${launcher%/*}/server.py" "$@"
