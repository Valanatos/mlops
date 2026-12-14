#!/bin/bash
# Only a dedicated, disposable clone. The main stack must have released its GPU.
set -euo pipefail
export PROJECT=nimbus3_repro ENV_FILE=.env CONFIG=baseline BUILD_TAG=repro APP_PORT=8088 TRACE_PORT=6016
export RUN_ID=${RUN_ID:-clone-check}
test ! -f .env
mkdir -p "artifacts/$RUN_ID/repro"
git rev-parse HEAD
python3 tools/validate_data.py
function check_nimbus_records {
    bash ops/compose.sh run --no-deps --rm -T --user "$(id -u):$(id -g)" runner python -m bench.persistence "$1"
}
function check_nimbus_gpu {
    nvidia-smi --query-gpu=name,memory.free --format=csv
}
check_nimbus_gpu
time make up
make seed
check_nimbus_records before
make seed
check_nimbus_records seed
make down
check_nimbus_gpu
time make up
check_nimbus_records after
bash ops/compose.sh stop llm
check_nimbus_gpu
bash ops/compose.sh start llm
make health
check_nimbus_records llm
make clean
test -z "$(bash ops/compose.sh ps -aq)"
echo "clean clone sequence OK"
