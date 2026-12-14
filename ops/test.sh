#!/bin/bash
set -euo pipefail
export PROJECT="$PROJECT-contract" ENV_FILE=.env.contract BUILD_TAG=contract MOCK=1 COMPOSE_PROFILES=contracts
export LLM_BASE_URL=http://simulator:8000/v1 LLM_MODEL=test-double PHOENIX=disabled
make build
trap 'bash ops/compose.sh down -v' EXIT
bash ops/compose.sh up -d db bootstrap desk simulator
bash ops/compose.sh run --no-deps --rm -T --user "$(id -u):$(id -g)" runner python -m pytest -q -p no:cacheprovider --junitxml="artifacts/$RUN_ID/tests/junit.xml"
