SHELL := /bin/bash
PROJECT ?= nimbus3
ENV_FILE ?= .env
CONFIG ?= baseline
RUN_ID ?= local
CONCURRENCY ?= 4
GIT_REV := $(if $(wildcard .git),$(shell git rev-parse HEAD),archive)
export PROJECT ENV_FILE CONFIG RUN_ID CONCURRENCY GIT_REV
C = bash ops/compose.sh
R = $(C) run --rm --no-deps -T --user "$$(id -u):$$(id -g)" runner
.PHONY: init up health seed test down clean eval load verify-evidence chat probe smoke dev rollback build review extra judge tables burst writable-run
init:
	python3 ops/env.py "$(ENV_FILE)"
	mkdir -p artifacts/$(RUN_ID)
build: init
	test -s requirements.lock
	$(C) build bootstrap
up: build
	@if [ "$${MOCK:-0}" = "0" ]; then python3 ops/weights.py; fi
	$(C) up -d
	$(MAKE) health
health: init
	$(C) ps
	$(C) exec -T agent python -m ops.health
seed: init
	$(C) run --rm --no-deps -T bootstrap
down: init
	$(C) down
clean: init
	$(C) down -v
chat:
	python3 ops/cli.py
probe: writable-run init
	$(R) python -m ops.probe
.PHONY: train-topics guard-check guard-mix
train-topics: writable-run init
	$(R) python -m bench.train_topics
guard-check: writable-run init
	$(R) python -m bench.protection dialogue
	$(R) python -m bench.protection holdout
	$(R) python -m bench.fresh
guard-mix: writable-run init
	mkdir -p artifacts/$(RUN_ID)/protection
	@test -f artifacts/$(RUN_ID)/protection/topic.json || cp config/topic.json artifacts/$(RUN_ID)/protection/topic.json
	$(R) python -m bench.mixed control
	$(R) python -m bench.mixed guarded
	python3 -m bench.guard_report $(RUN_ID)
writable-run:
	@[[ "$$RUN_ID" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$$ && "$${RUN_ID,,}" != hw3-support ]] || \
	  { echo "Use a fresh RUN_ID for experiments"; exit 1; }
	@if [[ -e .git ]]; then \
	  files=$$(git ls-files -- "artifacts/$$RUN_ID/") || exit 1; \
	  test -z "$$files" || { echo "Use a fresh RUN_ID for experiments"; exit 1; }; \
	fi

test: writable-run
	bash ops/test.sh
smoke dev eval rollback extra burst: writable-run init
	$(R) python -m bench.run $@
load: writable-run init
	python3 ops/measure.py
judge: writable-run init
	$(R) python -m bench.grade
	python3 -m bench.stats $(RUN_ID)
verify-evidence:
	python3 -m bench.verify hw3-support
tables:
	python3 -m bench.report hw3-support
review:
	python3 -m bench.evidence hw3-support --review
