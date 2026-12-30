# Three trees: src/ = shared source (code + web); data/<env>/ = each instance's
# tracked file-DB (sources.json, venues.json, ...); dist/<env>/ = the built +
# served runtime (gitignored). `make build/deploy ENV=<env>` assembles a
# self-contained dist/<env>/ (copied code + web + sources/venues + generated
# data/) that the services run from. Same flow for dev and prod — no promotion,
# except `promote-sources` to copy dev's file-DB sources into prod.
ENV  ?= dev
HOST ?= 127.0.0.1
PORT ?= $(if $(filter prod,$(ENV)),8781,8780)

# Never litter the source/dist trees with __pycache__ — exported to every recipe's
# Python (refresh, tooling, run). The systemd units set the same var for the timers.
export PYTHONDONTWRITEBYTECODE := 1

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

VENV := .venv
PY   := $(VENV)/bin/python
DIST := dist/$(ENV)
# Tooling reads/writes the SOURCE file-DB (data/<env>) but sends generated output
# (reports, .bak, scratch) to the dist via ASTORIA_DATA, so data/ stays pristine.
TOOL := ASTORIA_BASE=$(CURDIR)/data/$(ENV) ASTORIA_DATA=$(CURDIR)/$(DIST)/data $(PY)

.PHONY: setup
setup: ## Create the venv + install refresh/discover dependencies
	python3 -m venv $(VENV)
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -r requirements.txt
	@echo "venv ready: $(PY)"

.PHONY: clean-pyc
clean-pyc: ## Remove any stray __pycache__/*.pyc from the source + dist trees (not .venv)
	find . -path ./.venv -prune -o -name __pycache__ -type d -print0 | xargs -0 rm -rf
	@echo "cleaned __pycache__"

# --- build + deploy (identical flow for any ENV) ------------------------------
.PHONY: build
build: ## Assemble dist/<env>/ from src/ (code+web) + data/<env>/ (file-DB); keeps generated data/
	@mkdir -p $(DIST)/data
	rsync -a --delete src/scrapers/ $(DIST)/scrapers/
	rsync -a --delete src/pagegen/ $(DIST)/pagegen/
	cp src/serve.py src/refresh.py $(DIST)/
	cp data/$(ENV)/sources.json $(DIST)/sources.json
	cp data/$(ENV)/venues.json $(DIST)/venues.json 2>/dev/null || echo '{}' > $(DIST)/venues.json
	cp data/$(ENV)/site.json $(DIST)/site.json 2>/dev/null || echo '{"base_url":"","indexable":false}' > $(DIST)/site.json
	rsync -a --delete src/web/ $(DIST)/web/
	@# Dev gets a distinct (violet) PWA/browser icon so the installed dev app is
	@# tellable from prod's evergreen at a glance. favicon.dev.svg is the tracked
	@# source of the variant; overlay it onto dev's favicon, and never ship it as
	@# its own file in either env.
	@if [ "$(ENV)" = "dev" ]; then cp src/web/favicon.dev.svg $(DIST)/web/favicon.svg; fi
	rm -f $(DIST)/web/favicon.dev.svg
	@echo "built $(DIST) (generated data/ preserved)"

.PHONY: deploy
deploy: build ## Build + refresh one env (ENV=dev|prod). The uniform 'make it live'.
	@$(MAKE) --no-print-directory refresh ENV=$(ENV)
	@echo "deployed $(ENV). serve reads web/data live; restart only if serve.py changed:"
	@echo "  make svc-restart ENV=$(ENV)"

.PHONY: refresh
refresh: ## Refresh the DEPLOYED dist's data (no rebuild) — what the timer runs
	@# Load .geocode.env (Google) so refresh geocodes new locations; write pins back
	@# to the TRACKED cache (ASTORIA_VENUES) so they survive dist rebuilds.
	set -a; [ -f .geocode.env ] && . ./.geocode.env; set +a; \
	cd $(DIST) && ASTORIA_VENUES=$(CURDIR)/data/$(ENV)/venues.json $(CURDIR)/$(PY) refresh.py

.PHONY: run
run: build ## Serve one env locally (ENV=dev|prod; PORT auto 8780/8781)
	cd $(DIST) && HOST=$(HOST) PORT=$(PORT) python3 serve.py

.PHONY: refresh-report
refresh-report: ## Show the deployed env's last per-source diagnostics
	@$(PY) -c "import json; r=json.load(open('$(DIST)/data/refresh_report.json')); \
print('[$(ENV)] ran', r['ran_at']); print(); \
print('PARSER PROBLEMS ({}):'.format(len(r['problems']))); \
[print('  {:22} [{:11}] {}'.format(p['name'][:22], p['type'], p['detail'] or p['status'])) for p in r['problems']]; \
print(); print('ALL SOURCES:'); \
[print('  {:5} {:22} [{:11}] events={}'.format(s['status'], s['name'][:22], s['type'], s['events'])) for s in r['sources']]"

# --- dev tooling (operates on the SOURCE config, then you deploy) -------------
.PHONY: discover
discover: ## LLM-find NEW sources -> data/<env>/, then deploy that env
	$(TOOL) src/discover.py
	@$(MAKE) --no-print-directory deploy ENV=$(ENV)

.PHONY: discover-dry
discover-dry: ## Print discovery finds, write nothing
	$(TOOL) src/discover.py --dry-run

.PHONY: verify-rules
verify-rules: ## No-LLM drift check of curated recurring rules (source file-DB)
	$(TOOL) src/scripts/verify_rules.py

.PHONY: check-dupes
check-dupes: ## Flag residual duplicate events in the deployed calendar (no LLM)
	$(TOOL) src/scripts/check_dupes.py

.PHONY: dupe-scan
dupe-scan: ## LLM-find residual duplicate events in the deployed calendar (read-only)
	$(TOOL) src/dupes_scan.py

.PHONY: dupe-scan-dry
dupe-scan-dry: ## Print dupe finds, write nothing
	$(TOOL) src/dupes_scan.py --dry-run

.PHONY: dupes-job
dupes-job: ## Daily self-healing dupe job (headless agent on dev, backstop gates prod)
	$(TOOL) src/dupes_job.py

.PHONY: dupes-job-dry
dupes-job-dry: ## Dry-run: refresh dev + run both finders, change/deploy nothing
	$(TOOL) src/dupes_job.py --dry-run

.PHONY: curate-job
curate-job: ## Nightly unattended curate (headless agent on dev, gates, prod-on-green)
	$(TOOL) src/curate_job.py

.PHONY: curate-job-dry
curate-job-dry: ## Dry-run: print the curate brief + agent command, change nothing
	$(TOOL) src/curate_job.py --dry-run

.PHONY: test
test: ## Run the full offline test suite (every tests/test_*.py)
	@total=0; failed=0; \
	for f in tests/test_*.py; do \
		total=$$((total + 1)); \
		if $(PY) "$$f"; then \
			echo "PASS $$f"; \
		else \
			echo "FAIL $$f"; \
			failed=$$((failed + 1)); \
		fi; \
	done; \
	echo; \
	echo "$$((total - failed))/$$total test suites passed"; \
	[ "$$failed" -eq 0 ]

.PHONY: test-dupes
test-dupes: ## Unit tests for the dupe-job (gate, runner, notify)
	$(PY) tests/test_dupes_gate.py
	$(PY) tests/test_dupes_job.py
	$(PY) tests/test_notify.py

.PHONY: test-geocache
test-geocache: ## Test the refresh auto-committing its geocode-cache growth (temp repo, offline)
	$(PY) tests/test_geocache_commit.py

.PHONY: test-dupescan
test-dupescan: ## Run the dupe-finder helper tests (autonomous dupes gate calls this by name)
	$(PY) tests/test_dupes_scan.py

# Pattern rule for every other suite: `make test-X` runs tests/test_X.py.
test-%: ; $(PY) tests/test_$*.py

.PHONY: lint
lint: ## ruff check (config in pyproject.toml; run `make setup-dev` first)
	$(VENV)/bin/ruff check .

.PHONY: setup-dev
setup-dev: ## Install dev-only tooling (ruff) into the venv
	$(PY) -m pip install --quiet -r requirements-dev.txt
	@echo "dev tools ready: $(VENV)/bin/ruff"

.PHONY: check-links
check-links: ## Check next-7-days event links resolve + show the event (no LLM)
	$(TOOL) src/scripts/check_links.py

.PHONY: geocode
geocode: ## Geocode event locations missing from data/<env>/venues.json (FORCE=1 re-does all)
	@# Auto-load .geocode.env if present (GEOCODER=google + GOOGLE_GEOCODING_KEY);
	@# otherwise falls back to free Nominatim.
	set -a; [ -f .geocode.env ] && . ./.geocode.env; set +a; \
	$(TOOL) src/scripts/geocode_venues.py $(CURDIR)/$(DIST)/data/communities.json $(if $(FORCE),--force,)

# --- dev -> prod: copy data sources (the one cross-env content flow) ----------
.PHONY: promote-sources
promote-sources: ## Copy data/dev/sources.json -> data/prod (shows diff; then deploy prod)
	@echo "=== sources.json  prod <- dev  ('+' lands in prod) ==="
	@diff -u data/prod/sources.json data/dev/sources.json || true
	cp data/dev/sources.json data/prod/sources.json
	cp data/dev/venues.json data/prod/venues.json
	@echo "Promoted sources + venues. Then: make deploy ENV=prod  &&  git commit data/prod/{sources,venues}.json"

# --- systemd (services run from dist/<env>) -----------------------------------
# Units are TEMPLATES: @REPO_DIR@/@USER@/@HOME@ get filled in at render time, so
# the same systemd/*.{service,timer} work unmodified on any machine/checkout.
UNITS := astoria-calendar-dev.service astoria-calendar-prod.service \
         astoria-calendar-dev-refresh.service astoria-calendar-dev-refresh.timer \
         astoria-calendar-prod-refresh.service astoria-calendar-prod-refresh.timer \
         astoria-calendar-dev-discover.service astoria-calendar-dev-discover.timer \
         astoria-calendar-dupes.service astoria-calendar-dupes.timer \
         astoria-calendar-curate.service astoria-calendar-curate.timer
RENDER_DIR ?= /tmp/astoria-calendar-units

.PHONY: render-units units
units: render-units ## Alias for render-units
render-units: ## Render systemd/*.{service,timer} templates into RENDER_DIR for inspection
	@# Units bake in this checkout's path; refuse to render from a git worktree,
	@# or an install would point the live services at a scratch checkout.
	@if [ "$$(git rev-parse --git-dir)" != "$$(git rev-parse --git-common-dir)" ] && [ -z "$(ALLOW_WORKTREE)" ]; then \
		echo "refusing: this is a git worktree (set ALLOW_WORKTREE=1 to render anyway)"; exit 1; fi
	@mkdir -p $(RENDER_DIR)
	@for u in $(UNITS); do \
		sed -e 's#@REPO_DIR@#$(CURDIR)#g' \
		    -e 's#@USER@#$(shell id -un)#g' \
		    -e 's#@HOME@#$(HOME)#g' \
		    systemd/$$u > $(RENDER_DIR)/$$u; \
	done
	@echo "rendered $(words $(UNITS)) units -> $(RENDER_DIR)"

.PHONY: install
install: ## Build both dists, render + install units, start servers + refresh timers (sudo)
	@$(MAKE) --no-print-directory build ENV=dev
	@$(MAKE) --no-print-directory build ENV=prod
	@$(MAKE) --no-print-directory render-units
	sudo cp $(addprefix $(RENDER_DIR)/,$(UNITS)) /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable --now astoria-calendar-dev.service astoria-calendar-prod.service
	sudo systemctl enable --now astoria-calendar-dev-refresh.timer astoria-calendar-prod-refresh.timer
	@# The LLM jobs are opt-in: they need an authenticated `claude` CLI, and the
	@# curate job commits and promotes to prod on its own. No discover timer either:
	@# discovery runs inside the nightly curate job.
	@systemctl list-timers 'astoria-calendar-*' --no-pager || true
	@echo "Optional LLM jobs (need the claude CLI): make dupes-install  /  make curate-install"

.PHONY: dupes-install
dupes-install: ## Install + enable just the daily dupe-job timer (sudo)
	@$(MAKE) --no-print-directory render-units
	sudo cp $(RENDER_DIR)/astoria-calendar-dupes.service $(RENDER_DIR)/astoria-calendar-dupes.timer /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable --now astoria-calendar-dupes.timer
	@systemctl list-timers 'astoria-calendar-dupes*' --no-pager || true

.PHONY: curate-install
curate-install: ## Install + enable just the nightly curate-job timer (sudo)
	@$(MAKE) --no-print-directory render-units
	sudo cp $(RENDER_DIR)/astoria-calendar-curate.service $(RENDER_DIR)/astoria-calendar-curate.timer /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable --now astoria-calendar-curate.timer
	@systemctl list-timers 'astoria-calendar-curate*' --no-pager || true

.PHONY: reinstall
reinstall: ## Re-render + re-copy units + restart both servers (after editing a unit) (sudo)
	@$(MAKE) --no-print-directory render-units
	sudo cp $(addprefix $(RENDER_DIR)/,$(UNITS)) /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl restart astoria-calendar-dev.service astoria-calendar-prod.service

.PHONY: svc-restart
svc-restart: ## Restart one env's server — only needed if serve.py changed (sudo)
	sudo systemctl restart astoria-calendar-$(ENV).service
	@systemctl status astoria-calendar-$(ENV).service --no-pager || true

.PHONY: svc-status
svc-status: ## Show both env servers' status
	systemctl status astoria-calendar-dev.service astoria-calendar-prod.service --no-pager || true

.PHONY: svc-logs
svc-logs: ## Follow one env's server logs (ENV=dev|prod)
	journalctl -u astoria-calendar-$(ENV).service -f

.PHONY: refresh-now
refresh-now: ## Trigger one scheduled refresh immediately (ENV=dev|prod) (sudo)
	sudo systemctl start astoria-calendar-$(ENV)-refresh.service
	@systemctl status astoria-calendar-$(ENV)-refresh.service --no-pager || true

.PHONY: refresh-status
refresh-status: ## Show all astoria-calendar timer schedules
	systemctl list-timers 'astoria-calendar-*' --no-pager || true

.PHONY: uninstall
uninstall: ## Stop + remove all astoria-calendar units (sudo)
	-sudo systemctl disable --now astoria-calendar-dev.service astoria-calendar-prod.service \
	    astoria-calendar-dev-refresh.timer astoria-calendar-prod-refresh.timer \
	    astoria-calendar-dev-discover.timer astoria-calendar-dupes.timer \
	    astoria-calendar-curate.timer
	-sudo rm -f $(addprefix /etc/systemd/system/,$(UNITS))
	sudo systemctl daemon-reload
