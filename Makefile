SHELL := /bin/sh
PYTHON ?= python3
PNPM ?= pnpm
STAGED ?= 0
BASE_SHA ?=
REF ?=
SKILLS_SOURCE ?=
AFFECTED_FILTER ?=
_IS_DARWIN := $(filter Darwin,$(shell uname -s))
_SHOULD_OFFLOAD := $(if $(and $(_IS_DARWIN),$(strip $(UNPOLAR_LINUX_HOST)),$(if $(filter 1,$(UNPOLAR_LOCAL_ONLY)),,yes),$(if $(filter 1,$(STAGED)),,yes)),1,0)

export UNPOLAR_OFFLOAD_CMD = $(value CMD)

.PHONY: help bootstrap install-hooks skills-sync check-skills gen-arch-diagram check-arch-diagram check-fast-portable check-hygiene check-format check-lint check-fast-staged check-fast-local check-fast check-contract-version check-type check-documents check-test check-pack check-local check check-live-sites check-all release-publish test mac-preflight offload-check-host offload-fast offload-check offload-cmd

help:
	@echo "Targets: bootstrap, install-hooks, skills-sync REF=<commit>, check-skills, gen-arch-diagram, check-arch-diagram, check-fast, check-fast-portable, check-hygiene, check-format, check-lint, check-contract-version, check-type, check-documents, check-test, check-pack, check, check-live-sites, check-all, release-publish, offload-check-host, offload-fast, offload-check, offload-cmd"

bootstrap: install-hooks
	@$(PNPM) install --frozen-lockfile

install-hooks:
	@sh tools/install-hooks.sh

skills-sync:
	@if [ -z "$(REF)" ]; then echo "Usage: make skills-sync REF=<commit-sha>" >&2; exit 1; fi
	@if [ -n "$(SKILLS_SOURCE)" ]; then \
		$(PYTHON) tools/sites skills-sync --ref "$(REF)" --source "$(SKILLS_SOURCE)"; \
	else \
		$(PYTHON) tools/sites skills-sync --ref "$(REF)"; \
	fi

# Verifies lock hashes and upstream main provenance (SKL-01). Set SKILLS_SOURCE=<local-git-repo>
# for offline local checks; ignored when CI=true so CI always verifies canonical GitHub.
check-skills:
	@if [ -n "$(SKILLS_SOURCE)" ] && [ "$${CI:-}" != "true" ]; then \
		$(PYTHON) tools/sites check-skills --verify-source --source "$(SKILLS_SOURCE)"; \
	else \
		$(PYTHON) tools/sites check-skills --verify-source; \
	fi

# Advisory/nightly architecture diagram generator and DIAG-01 drift check (ADR-0064).
# Kept out of check-fast, check, and pre-commit by design.
gen-arch-diagram:
	@$(PYTHON) tools/sites gen-arch-diagram

check-arch-diagram:
	@$(PYTHON) tools/sites check-arch-diagram

check-fast-portable:
	@if [ -n "$(BASE_SHA)" ]; then \
		$(PYTHON) tools/sites check-fast-portable --base "$(BASE_SHA)"; \
	else \
		$(PYTHON) tools/sites check-fast-portable; \
	fi
	@$(PYTHON) -m unittest discover -s tools/tests -p 'test_*.py'

check-hygiene:
	@if [ "$(STAGED)" = "1" ]; then \
		$(PYTHON) tools/sites check-hygiene --staged; \
	elif [ -n "$(BASE_SHA)" ]; then \
		$(PYTHON) tools/sites check-hygiene --base "$(BASE_SHA)"; \
	else \
		$(PYTHON) tools/sites check-hygiene; \
	fi

check-format:
	@$(PNPM) run format:check

check-lint:
	@$(PNPM) --filter @unpolar/sites-contract run build
	@$(PNPM) run lint

check-fast-staged:
	@$(PYTHON) tools/sites check-fast-portable --staged
	@$(PYTHON) tools/sites check-hygiene --staged
	@$(MAKE) check-format
	@$(MAKE) check-lint

check-fast-local: check-fast-portable check-hygiene check-format check-lint

check-fast:
ifeq ($(_SHOULD_OFFLOAD),1)
	@$(PYTHON) tools/rex-offload -- sh -c 'pnpm install --frozen-lockfile --silent && make check-fast-local BASE_SHA="$(BASE_SHA)"'
else
	@$(MAKE) check-fast-local
endif

check-type:
	@if [ -n "$(AFFECTED_FILTER)" ]; then \
		$(PNPM) --filter @unpolar/sites-contract run build; \
		$(PNPM) $(AFFECTED_FILTER) run typecheck; \
	else \
		$(PNPM) run build; \
		$(PNPM) run typecheck; \
	fi

check-documents:
	@$(PNPM) --filter @unpolar/sites-contract run build
	@$(PYTHON) tools/sites check-documents

check-test:
	@mkdir -p build/results
	@env -u BASE_SHA -u MAKEFLAGS -u MFLAGS -u MAKELEVEL -u STAGED $(PNPM) run test

check-contract-version:
	@if [ -n "$(BASE_SHA)" ]; then \
		$(PYTHON) tools/sites check-contract-version --base "$(BASE_SHA)"; \
	else \
		$(PYTHON) tools/sites check-contract-version; \
	fi

check-pack:
	@$(PNPM) run pack:dry-run

check-local: check-fast-local check-contract-version check-type check-documents check-test check-pack

check:
ifeq ($(_SHOULD_OFFLOAD),1)
	@$(PYTHON) tools/rex-offload -- sh -c 'pnpm install --frozen-lockfile --silent && make check-local BASE_SHA="$(BASE_SHA)" AFFECTED_FILTER="$(AFFECTED_FILTER)"'
else
	@$(MAKE) check-local
endif

release-publish:
	@$(PYTHON) tools/sites release-publish --publish --out-dir build/release

check-live-sites: mac-preflight
	@$(PYTHON) .agents/skills/verify-live-sites/scripts/verify_live_sites.py pre-push \
		--evidence-dir /tmp/verify-live-sites-proof

check-all: check
	@$(PYTHON) .agents/skills/verify-sites-contract/scripts/verify_sites_contract.py all \
		--evidence-dir /tmp/verify-sites-contract-proof
	@$(PYTHON) .agents/skills/verify-performance-sync/scripts/verify_performance_sync.py all \
		--branch-safe --evidence-dir /tmp/verify-performance-sync-sites-proof
	@$(MAKE) check-live-sites

test: check

mac-preflight:
	@$(PYTHON) tools/rex-offload --mac-preflight

offload-check-host:
	@$(PYTHON) tools/rex-offload --check

offload-fast:
	@$(PYTHON) tools/rex-offload -- sh -c 'pnpm install --frozen-lockfile --silent && make check-fast-local'

offload-check:
	@$(PYTHON) tools/rex-offload -- sh -c 'pnpm install --frozen-lockfile --silent && make check-local'

offload-cmd:
	@$(PYTHON) tools/rex-offload --cmd-env UNPOLAR_OFFLOAD_CMD
