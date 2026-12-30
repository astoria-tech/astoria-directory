# Deployment

The reference deployment is a single always-on Linux host (a small
single-board computer is enough) running both environments from one checkout:

- two static servers on loopback ports, one per environment;
- a refresh timer per environment;
- optional LLM job timers (nightly curate, which runs discovery, and the dupe job);
- a reverse proxy in front for TLS, and optionally a CDN.

## Build and deploy flow

```
make build ENV=<env>     src/ + data/<env>/  ->  dist/<env>/   (code, web, registry copies)
make refresh ENV=<env>   run refresh.py inside dist/<env>/     (regenerates data/ and pages/)
make deploy ENV=<env>    build, then refresh
```

`build` preserves `dist/<env>/data/` and `dist/<env>/pages/`, so redeploying
never loses generated output or shared page URLs.

Servers read files on every request. After a deploy:

- data, pages and frontend changes are live immediately;
- a change to `serve.py` needs `make svc-restart ENV=<env>`;
- a change to `style.css` or `app.js` needs the `?v=` token in
  `src/web/index.html` bumped (see [architecture.md](architecture.md#caching)).

A typical change:

```bash
# edit src/ or data/dev/
make deploy ENV=dev
make refresh-report ENV=dev
# check the dev site, then:
make promote-sources        # only if data/dev/sources.json changed
make deploy ENV=prod
git commit ...
```

## Makefile targets

`ENV` defaults to `dev`. `PORT` defaults to 8780 for dev and 8781 for prod.
Targets marked sudo call `sudo`.

### Setup and build

| Target | Description |
|---|---|
| `help` | Show this help |
| `setup` | Create the venv and install refresh and discover dependencies |
| `clean-pyc` | Remove stray `__pycache__`/`*.pyc` from the source and dist trees (not `.venv`) |
| `build` | Assemble `dist/<env>/` from `src/` (code and web) and `data/<env>/` (registry); keeps generated `data/` |
| `deploy` | Build and refresh one env. The uniform "make it live". |
| `refresh` | Refresh the deployed dist's data without rebuilding. What the timer runs. |
| `run` | Build, then serve one env locally |
| `refresh-report` | Show the deployed env's last per-source diagnostics |

### Content tooling

| Target | Description |
|---|---|
| `discover` | LLM-find new sources into `data/<env>/`, then deploy that env |
| `discover-dry` | Print discovery finds, write nothing |
| `verify-rules` | No-LLM drift check of curated recurring rules |
| `check-dupes` | Flag residual duplicate events in the deployed calendar (no LLM) |
| `dupe-scan` | LLM-find residual duplicate events in the deployed calendar (read-only) |
| `dupe-scan-dry` | Print dupe finds, write nothing |
| `dupes-job` | Daily self-healing dupe job (headless agent on dev, gated promotion to prod) |
| `dupes-job-dry` | Refresh dev and run both finders; change and deploy nothing |
| `curate-job` | Nightly unattended curate (discovery, headless agent on dev, gated promotion to prod) |
| `curate-job-dry` | Print the curate brief and the agent command; change nothing |
| `check-links` | Check next-7-days event links resolve and show the event (no LLM) |
| `geocode` | Geocode event locations missing from `data/<env>/venues.json` (`FORCE=1` redoes all) |
| `promote-sources` | Copy `data/dev/sources.json` and `venues.json` to `data/prod/` (shows the diff) |

### Tests and lint

| Target | Description |
|---|---|
| `test` | Run every test in `tests/` |
| `test-<name>` | Run one suite, `tests/test_<name>.py` (for example `test-dedupe`, `test-pages`, `test-eventbrite`) |
| `lint` | Run ruff (needs `requirements-dev.txt`) |
| `setup-dev` | Install dev-only tooling (ruff) into the venv |

### systemd (sudo)

| Target | Description |
|---|---|
| `render-units` (alias `units`) | Render `systemd/*.{service,timer}` templates into a dir for inspection, without installing them |
| `install` | Build both dists, render and install the units, start the servers and refresh timers. The LLM job timers are opt-in, below. |
| `dupes-install` | Install and enable only the daily dupe-job timer |
| `curate-install` | Install and enable only the nightly curate-job timer |
| `reinstall` | Re-render and re-copy units, restart both servers |
| `svc-restart` | Restart one env's server. Only needed if `serve.py` changed. |
| `svc-status` | Show both servers' status |
| `svc-logs` | Follow one env's server logs |
| `refresh-now` | Trigger one scheduled refresh immediately |
| `refresh-status` | Show all timer schedules |
| `uninstall` | Stop and remove the units |

## systemd units

The files in `systemd/` are templates. `make install` replaces `@REPO_DIR@`,
`@USER@` and `@HOME@` with the checkout path, the invoking user and that user's
home directory, then copies the units to `/etc/systemd/system/`.

| Unit | Type | Runs | Schedule |
|---|---|---|---|
| `astoria-calendar-dev.service` | long-running | `python3 serve.py` in `dist/dev`, `127.0.0.1:8780` | always |
| `astoria-calendar-prod.service` | long-running | `python3 serve.py` in `dist/prod`, `127.0.0.1:8781` | always |
| `astoria-calendar-dev-refresh.service` / `.timer` | oneshot | `refresh.py` in `dist/dev` | every 6 hours at :15 (00:15, 06:15, 12:15, 18:15), up to 3 min jitter |
| `astoria-calendar-prod-refresh.service` / `.timer` | oneshot | `refresh.py` in `dist/prod` | same |
| `astoria-calendar-curate.service` / `.timer` | oneshot | `make curate-job`: discovery, then an agent pass on dev, gates, promote to prod on green | daily 01:30 |
| `astoria-calendar-dev-discover.service` / `.timer` | oneshot | `discover.py` against `data/dev`, then `make deploy ENV=dev` | not enabled by `make install`; discovery runs inside the curate job. Kept for running by hand |
| `astoria-calendar-dupes.service` / `.timer` | oneshot | `make dupes-job` | daily 05:00, up to 10 min jitter |

Details:

- The servers use the system `python3`. `serve.py` has no dependencies.
- Refresh and discovery use the project venv.
- Refresh units set `ASTORIA_VENUES` to the tracked `data/<env>/venues.json` and
  load `.geocode.env` if present. Timeout is 600 seconds; the refresh caps its
  own fetch phase at 300.
- The curate unit loads `.notify-curate.env` if present. Timeout is three hours.
  It has the same sandboxing as the dupe unit, below.
- The dupe unit loads `.notify.env` if present. Timeout is one hour. It also
  sets `NoNewPrivileges=yes` and `InaccessiblePaths=-~/.aws -~/.ssh`: the agent
  reads scraped, untrusted event text, so it gets no path to cloud or SSH
  credentials and nothing it runs can gain privileges.
- Headless Chromium renders run with Playwright's sandbox left on
  (`chromium_sandbox=True` in `scrapers/headless.py`) rather than the
  `--no-sandbox` Playwright defaults to, since these fetchers render arbitrary
  third-party pages. The browser is the first of `chromium`,
  `chromium-browser`, `google-chrome` or `google-chrome-stable` on `PATH`; set
  `CHROMIUM_PATH` to use another binary.
- All timers are `Persistent=true`, so a missed run happens after the host
  comes back.
- All jobs run at `Nice=10`.
- The curate job (which runs discovery) and the dupe job need the Claude Code
  CLI installed and authenticated for the service user. `make install` does not
  enable their timers; `make curate-install` and `make dupes-install` do. Read
  [deduplication.md](deduplication.md) and [operations.md](operations.md) first:
  both jobs commit to git on their own, and the curate job promotes dev to prod
  when its gates pass.
- Refresh logs append to `dist/<env>/data/regenerate.log`. Server logs go to the
  journal (`make svc-logs ENV=<env>`).
- Stop a server with `systemctl stop astoria-calendar-<env>`, never with
  `pkill -f serve.py`, which matches any process with that name.

Editing a timer or a oneshot unit only needs the units re-copied and
`systemctl daemon-reload`. `make reinstall` also restarts both public servers.

## Reverse proxy and CDN

`serve.py` binds to `127.0.0.1`. Put a reverse proxy in front for TLS and a
public hostname. A minimal Caddy site:

```
calendar.example.org {
    reverse_proxy 127.0.0.1:8781
}
```

nginx works the same way with `proxy_pass http://127.0.0.1:8781;`.

The proxy should pass `Cache-Control` through unchanged. The headers are set for
a shared cache:

- versioned assets are immutable for a year;
- `/data/*` and landing pages are fresh for 5 minutes, then may be served stale
  for up to an hour only if the origin is failing;
- the HTML shell is fresh for 60 seconds.

Notes for Cloudflare:

- By default Cloudflare caches only static file extensions (CSS, JS, images,
  fonts) and honors the origin's `Cache-Control` for them. JSON, `.ics`, `.rss`
  and extensionless HTML pages are not edge-cached unless you add a cache rule.
  If you add one, set it to respect origin headers rather than override them.
- After a frontend change, a bumped `?v=` token is enough. You do not need to
  purge.
- `stale-if-error` only helps if the edge already holds a copy, which is why
  the HTML shell has a short positive `max-age` instead of `no-cache`.

## Secrets and env files

All three files are optional, gitignored, and live at the repo root.

**`.geocode.env`**, loaded by `make refresh`, `make geocode` and the refresh
units:

```
GEOCODER=google
GOOGLE_GEOCODING_KEY=...
```

Without it, geocoding uses OpenStreetMap Nominatim at one request per second.
Nominatim places street addresses well and small venues by name less well.
Google is only called for locations not already in the cache, so steady-state
cost is close to zero.

**`.notify.env`**, loaded by the dupe-job unit:

```
KUMA_PUSH_URL=https://status.example.org/api/push/XXXX
```

If set, the dupe job sends a GET to this URL with `status=up|down` and a short
`msg`. Any status-page tool that accepts push heartbeats will work.

**`.notify-curate.env`**, loaded by the curate-job unit, works the same way
with its own variable, so the two jobs report to separate monitors:

```
CURATE_KUMA_PUSH_URL=https://status.example.org/api/push/YYYY
```

## The geocode cache and auto-commits

The refresh writes newly geocoded locations to the tracked
`data/<env>/venues.json` and then commits that one file:

- the commit is scoped with `git commit -- <path>`, so other staged or dirty
  work is never included;
- it never pushes;
- a git error is logged and does not fail the refresh;
- set `ASTORIA_NO_AUTOCOMMIT=1` to turn it off.

Discovery commits its finds the same way.

This exists because the dupe job refuses to run on a dirty tree. If you turn
auto-commit off, commit cache growth yourself or the dupe job will skip runs.

Expect a steady trickle of `chore(data): geocode cache growth` commits. Push
them to your remote on your own schedule.

## Promoting dev to prod

Code and frontend are shared. The registry is per environment and is the only
thing promoted:

```bash
make promote-sources      # shows the diff, copies data/dev/{sources,venues}.json to data/prod/
make deploy ENV=prod
git commit data/prod/sources.json data/prod/venues.json -m "..."
```

`promote-sources` copies the whole file. If dev has unfinished work in
`sources.json`, either finish it first or make the prod edit by hand.

`site.json` is never promoted. It sets each environment's `base_url` and
whether search engines may index it.

## Running a single environment

Nothing requires two environments. To run prod only, enable
`astoria-calendar-prod.service` and its refresh timer, and edit
`data/prod/sources.json` directly. The dupe job and discovery assume dev
exists; skip them or run dev as well.
