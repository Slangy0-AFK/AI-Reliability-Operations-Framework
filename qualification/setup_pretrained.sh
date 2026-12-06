#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: sh qualification/setup_pretrained.sh NEW_VENV_DIR" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python=${PYTHON:-python3.12}
venv=$1
if [ -e "$venv" ]; then
    echo "Destination path must not already exist." >&2
    exit 1
fi
export PYTHONNOUSERSITE=1
"$python" -m venv --without-pip "$venv"
"$python" -m pip --python "$venv/bin/python" install pip==24.0
"$venv/bin/python" -m pip install --only-binary=:all: --no-deps \
    --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu'
"$venv/bin/python" -m pip install --only-binary=:all: -r "$root/requirements-pretrained-service-lock.txt"
"$venv/bin/python" -m pip check
