#!/bin/sh
set -eu

if [ "$#" -ne 2 ]; then
    echo "Usage: sh qualification/setup_isolated.sh NEW_VENV_DIR NEW_NODE_DEPS_DIR" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python=${PYTHON:-python3.12}
venv=$1
node_deps=$2

if [ -e "$venv" ] || [ -e "$node_deps" ]; then
    echo "Both destination paths must not already exist." >&2
    exit 1
fi

"$python" -m venv --without-pip "$venv"
"$python" -m pip --python "$venv/bin/python" install pip==24.0 -r "$root/requirements-rag-lock.txt"
"$venv/bin/python" -m pip check
mkdir -p "$node_deps"
cp "$root/mathmesh-deps/package.json" "$root/mathmesh-deps/package-lock.json" "$node_deps/"
npm ci --no-audit --no-fund --prefix "$node_deps"
