# Development tasks. Tests need a NetBox checkout: set NETBOX_ROOT to its netbox/ directory
# (the one containing manage.py), with this plugin installed and enabled.

netbox_root := env_var_or_default("NETBOX_ROOT", "")

default:
    @just --list

# Lint and compile-check
lint:
    ruff check .
    ruff format --check .
    python3 -m compileall -q netbox_planning tests tools
    python3 tools/vendor_assets.py verify

# Run the test suite inside NetBox (throwaway test database)
test:
    cd "{{netbox_root}}" && DJANGO_SETTINGS_MODULE=netbox.settings PYTHONPATH=. python "{{justfile_directory()}}/tools/run_tests.py" "{{justfile_directory()}}/tests"

# Fail if models and migrations disagree
migrations-check:
    cd "{{netbox_root}}" && python manage.py makemigrations netbox_planning --check --dry-run

# Extract translatable strings into every catalog under netbox_planning/locale.
# English is the source language. Needs GNU gettext and the NetBox settings.
messages:
    # Only the plugin's own languages (one -l per locale/<lang>): `--all` would also take every language in
    # NetBox's LOCALE_PATHS and create plugin catalogs for them. Add a language with `mkdir -p locale/<lang>/LC_MESSAGES`.
    # -P: the package directory must not shadow top-level modules (netbox_planning/graphql vs graphql-core).
    cd netbox_planning && DJANGO_SETTINGS_MODULE=netbox.settings PYTHONPATH="{{netbox_root}}:{{justfile_directory()}}" python -P -m django makemessages $(for d in locale/*/; do printf -- '-l %s ' "$(basename "$d")"; done) --no-location --ignore "tests/*" --ignore "migrations/*"

# Compile the plugin catalogs only. Django's compilemessages also recompiles the catalogs
# in NetBox's LOCALE_PATHS, so msgfmt is called directly, as compilemessages does.
compilemessages:
    for po in netbox_planning/locale/*/LC_MESSAGES/django.po; do msgfmt --check-format -o "${po%.po}.mo" "$po"; done

check: lint test migrations-check

# Browser suites against an isolated server and database (tests/e2e/README.md); needs Playwright
e2e:
    tests/e2e/e2e.sh setup
    tests/e2e/e2e.sh start
    python3 tests/e2e/e2e_m1.py; m1=$?; python3 tests/e2e/e2e_calendar.py; cal=$?; python3 tests/e2e/e2e_maintenance.py; mw=$?; python3 tests/e2e/e2e_m2.py; m2=$?; python3 tests/e2e/e2e_m3.py; m3=$?; python3 tests/e2e/e2e_m5.py; m5=$?; tests/e2e/e2e.sh stop; exit $((m1 | cal | mw | m2 | m3 | m5))

# One browser suite against the isolated server, e.g. `just e2e-suite m5` (setup, start, run, stop)
e2e-suite name:
    tests/e2e/e2e.sh setup
    tests/e2e/e2e.sh start
    python3 tests/e2e/e2e_{{name}}.py; rc=$?; tests/e2e/e2e.sh stop; exit $rc

# Drop the isolated browser-test database and state
e2e-teardown:
    tests/e2e/e2e.sh teardown

# Release gate: versions, build, package contents
verify: check
    python3 tools/verify_release.py versions
    rm -rf dist && python3 -m build && python3 -m twine check dist/*
    python3 tools/verify_release.py package dist/*.whl dist/*.tar.gz
