#!/bin/sh
set -eu

launcher=$(readlink -f -- "$0")
project_dir=${launcher%/*}
data_dir=${WORKLOG_DATA_DIR:-"$project_dir/data"}
image=work-journal:local

if [ -z "${PYTHON_IMAGE:-}" ]; then
    PYTHON_IMAGE=$(sed -n 's/\r$//; s/^PYTHON_IMAGE=//p' "$project_dir/.env")
fi
: "${PYTHON_IMAGE:?请在项目根目录的 .env 中设置 PYTHON_IMAGE}"
docker build --build-arg "PYTHON_IMAGE=$PYTHON_IMAGE" --tag "$image" "$project_dir"

umask 077
mkdir -p -- "$data_dir"
data_dir=$(CDPATH= cd -- "$data_dir" && pwd -P)
exec docker run --rm --init --name work-journal \
    --network host --hostname "$(hostname)" \
    --user "$(id -u):$(id -g)" \
    --volume "$data_dir:/data" \
    "$@" "$image"
