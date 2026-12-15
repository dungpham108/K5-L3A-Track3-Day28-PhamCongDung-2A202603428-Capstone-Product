"""Single source of truth for the HS256 JWT signing secret.

The secret MUST come from the ``JWT_SECRET_KEY`` environment variable. A dev-only
fallback exists so unit tests and local runs without Docker keep working, but it is
refused whenever ``APP_ENV`` is ``production`` or ``staging`` so a deployment can
never silently run with a publicly known key.
"""

import logging
import os

DEV_INSECURE_JWT_SECRET = "dev-only-insecure-jwt-secret-do-not-use-in-production"

_STRICT_ENVS = {"production", "prod", "staging"}
_MIN_SECRET_LENGTH = 32

_logger = logging.getLogger("packages.common.security.jwt_secret")
_warned = False


def get_jwt_secret() -> str:
    """Return the JWT secret from env, failing closed outside dev/test environments."""
    global _warned
    secret = (os.getenv("JWT_SECRET_KEY") or "").strip()
    app_env = (os.getenv("APP_ENV") or "development").strip().lower()

    if secret:
        if app_env in _STRICT_ENVS and (secret == DEV_INSECURE_JWT_SECRET or len(secret) < _MIN_SECRET_LENGTH):
            raise RuntimeError(
                f"JWT_SECRET_KEY is too weak for APP_ENV={app_env}: use a random value of at least "
                f"{_MIN_SECRET_LENGTH} characters (e.g. `openssl rand -hex 32`)."
            )
        return secret

    if app_env in _STRICT_ENVS:
        raise RuntimeError(f"JWT_SECRET_KEY must be set when APP_ENV={app_env}.")

    if not _warned:
        _logger.warning("JWT_SECRET_KEY is not set; using the dev-only insecure secret (APP_ENV=%s).", app_env)
        _warned = True
    return DEV_INSECURE_JWT_SECRET
