"""Production mode settings."""

# Python imports
from copy import deepcopy

# app imports
# for now fetch the development settings only
from .development import *

SECURE_HSTS_SECONDS = 3600
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
DEBUG = False


# Reduce routine production logging while preserving error reporting.
LOGGING = deepcopy(LOGGING)
LOGGING["root"]["level"] = "INFO"
for handler in ("file", "htmx_file", "file_info", "file_debug"):
    LOGGING["handlers"][handler]["level"] = "INFO"
for logger in ("django_auth_adfs", "celery_tasks", "htmx_views.views"):
    LOGGING["loggers"][logger]["level"] = "INFO"
