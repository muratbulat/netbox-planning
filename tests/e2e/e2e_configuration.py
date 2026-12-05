"""
NetBox configuration overlay for the isolated browser test server (tests/e2e/e2e.sh installs and selects it).

Imports the base installation's configuration (``NBP_E2E_BASE_CONFIGURATION``, default ``netbox.configuration``)
so no credentials are stored here, then moves every stateful resource away from it:

- its own PostgreSQL database (``NBP_E2E_DB``, must end in ``_e2e`` and differ from the base database), reached
  through its own role (``NBP_E2E_DB_USER``, default ``netbox_planning_e2e``) with a connection limit, so the
  server can never take more than that many of the connection slots it shares with the installation (e2e.sh setup
  creates the role; its password lives in the state directory, mode 0600);
- other Redis database numbers for tasks and caching;
- its own session and CSRF cookie names and a secret key derived from (not equal to) the base one, so sessions
  of the two instances are never interchangeable;
- no mail server of the installation (``EMAIL`` is emptied; ``NBP_E2E_EMAIL_PORT`` selects a loopback test sink);
- only this plugin enabled, ``DEBUG`` off (production-like), served by ``runserver`` on 127.0.0.1 only.

Any violation raises at import, before Django opens a connection.
"""

import hashlib
import importlib
import os

_base = importlib.import_module(os.environ.get("NBP_E2E_BASE_CONFIGURATION", "netbox.configuration"))
globals().update({name: value for name, value in vars(_base).items() if name.isupper()})


class E2EConfigurationError(RuntimeError):
    pass


_base_db = getattr(_base, "DATABASE", None) or getattr(_base, "DATABASES", {}).get("default", {})
_name = os.environ.get("NBP_E2E_DB", "netbox_planning_e2e")
if not _name.endswith("_e2e") or _name == _base_db.get("NAME"):
    raise E2EConfigurationError(f"Refusing database {_name!r}: it must end in '_e2e' and not be the base database.")
# runserver handles each request in a new thread; with persistent connections (the base CONN_MAX_AGE) every thread
# would leave one open, and a long suite run would exhaust the PostgreSQL server it shares with the installation.
_user = os.environ.get("NBP_E2E_DB_USER", "netbox_planning_e2e")
if _user == _base_db.get("USER") or not _user.endswith("_e2e"):
    raise E2EConfigurationError(f"Refusing role {_user!r}: use the dedicated '*_e2e' role, not the installation's.")
_password_file = os.environ.get("NBP_E2E_PWFILE") or os.path.join(os.environ.get("NBP_E2E_STATE", ""), "db_password")
try:
    with open(_password_file, encoding="utf-8") as _file:
        _password = _file.read().strip()
except OSError as e:
    raise E2EConfigurationError(f"No password for role {_user!r} ({_password_file}); run 'e2e.sh setup'.") from e
_e2e_db = {**_base_db, "NAME": _name, "USER": _user, "PASSWORD": _password, "CONN_MAX_AGE": 0}
if hasattr(_base, "DATABASES"):  # NetBox accepts one of the two forms, not both
    DATABASES = {**_base.DATABASES, "default": _e2e_db}
else:
    DATABASE = _e2e_db

_redis = _base.REDIS
_used = {_redis["tasks"].get("DATABASE", 0), _redis["caching"].get("DATABASE", 1)}
_tasks_db, _cache_db = [n for n in range(15, 1, -1) if n not in _used][:2]
if os.environ.get("NBP_E2E_REDIS_DB"):  # parallel instances: an explicit pair, never the live ones
    _tasks_db = int(os.environ["NBP_E2E_REDIS_DB"])
    _cache_db = _tasks_db + 1
    if {_tasks_db, _cache_db} & _used or not 2 <= _tasks_db <= 14:
        raise RuntimeError("NBP_E2E_REDIS_DB must be 2-14 and not one of the live Redis databases")
REDIS = {
    "tasks": {**_redis["tasks"], "DATABASE": _tasks_db},
    "caching": {**_redis["caching"], "DATABASE": _cache_db},
}

SECRET_KEY = hashlib.sha256(f"netbox-planning-e2e:{_base.SECRET_KEY}".encode()).hexdigest()
_port = os.environ.get("NBP_E2E_PORT", "8010")
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = [f"http://127.0.0.1:{_port}", f"http://localhost:{_port}"]
SESSION_COOKIE_NAME = "nbp_e2e_sessionid"
CSRF_COOKIE_NAME = "nbp_e2e_csrftoken"
PLUGINS = ["netbox_planning"]
PLUGINS_CONFIG = {}
# Mail: never the installation's mail server. Without NBP_E2E_EMAIL_PORT nothing is configured (no mail is sent);
# with it, mail goes to the local sink (tools/lab/smtp_sink.py) on 127.0.0.1 only and links use this server's address.
EMAIL = {}
_email_port = os.environ.get("NBP_E2E_EMAIL_PORT")
if _email_port:
    if not _email_port.isdigit() or not 1024 <= int(_email_port) <= 65535:
        raise E2EConfigurationError(
            f"Refusing NBP_E2E_EMAIL_PORT {_email_port!r}: a local port 1024-65535 is expected."
        )
    EMAIL = {"SERVER": "127.0.0.1", "PORT": int(_email_port), "FROM_EMAIL": "planning@example.invalid", "TIMEOUT": 10}
    PLUGINS_CONFIG = {"netbox_planning": {"email_notifications": True, "base_url": f"http://127.0.0.1:{_port}"}}
DEBUG = False
LOGGING = {}
