#!/bin/sh
set -eu

launcher=$(readlink -f -- "$0")
project_dir=${launcher%/*}
data_dir=${WORKLOG_DATA_DIR:-"$project_dir/data"}
image=work-journal:local

docker build --build-arg PYTHON_IMAGE --tag "$image" "$project_dir"

umask 077
mkdir -p -- "$data_dir"
data_dir=$(CDPATH= cd -- "$data_dir" && pwd -P)
exec docker run --rm --init --name work-journal \
    --network host --hostname "$(hostname)" \
    --user "$(id -u):$(id -g)" \
    --volume "$data_dir:/data" \
    "$@" "$image"
