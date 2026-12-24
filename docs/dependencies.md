# Dependencies: pins, weekly rot check, yearly upgrade window

Everything the app runs on is pinned. Nothing floats: a deploy installs
`requirements.lock`, and the interpreter version is fixed in four places that
must agree.

## The pin chain

| File | What it pins |
|---|---|
| `.python-version` | Python 3.15.0 (local venv) |
| `render.yaml` → `PYTHON_VERSION` | Python 3.15.0 on Render |
| `.github/workflows/quality-gates.yml` → `python-version` | Python 3.15 in CI |
| `pyproject.toml` → `[tool.mypy] python_version` | type-check target |
| `requirements.txt` | direct dependencies, exact `==` pins |
| `requirements.lock` | the fully resolved runtime set (what Render and CI install) |
| `requirements-dev.txt` | `-r requirements.lock` plus ruff, mypy, pre-commit |

`trading/tests/test_packaging_manifests.py` asserts the chain agrees: the
Python version is the same in `.python-version`, `render.yaml`, CI and
`pyproject.toml`, and every direct pin in `requirements.txt` is present at the
same version in `requirements.lock`.

## Weekly rot check

`quality-gates.yml` also runs on a schedule (Mondays 06:00 UTC). The scheduled
run re-runs the full gate against the pinned lock — so a new Python patch, a
runner image change or a yanked wheel shows up within a week instead of at the
next deploy — and prints `pip list --outdated` so the drift is visible in the
run log. The scheduled run never nudges the research loops (that step is
push-only).

## Yearly upgrade window

Once a year (first week of January) take one window to move the pins forward.
Current targets: **Python 3.15**, **Django 6.1.x** (currently 6.1.4).

1. Bump Python in `.python-version`, `render.yaml` (`PYTHON_VERSION`), the CI
   workflow and `pyproject.toml` (`[tool.mypy] python_version`).
2. Bump the direct pins in `requirements.txt` (Django first).
3. Rebuild a clean venv from `requirements.txt` and regenerate the lock:
   `.venv\Scripts\python.exe -m pip freeze > requirements.lock` (keep the
   header comment; the lock is runtime-only, so do not freeze a venv that has
   `requirements-dev.txt` installed).
4. `python -m pip check`, `python manage.py check --deploy`,
   `python manage.py makemigrations --check --dry-run`, then the canonical
   suite: `python manage.py test trading portfolio --shuffle=1729`.
5. Commit, push, watch the deploy; `/healthz/` must stay 200.

Patch releases (Django 6.1.x, Python 3.15.x) are applied in the same window or
sooner when a security fix lands; the weekly run is what tells you one is
waiting.
