"""Production mode settings."""

# Python imports
from copy import deepcopy

# Django imports
from django.core.exceptions import ImproperlyConfigured

# app imports
from .common import *  # NOQA  pylint: disable=unused-import,wildcard-import
from .credentials import load_credential_settings

credential_settings = load_credential_settings()
if credential_settings is None:
    raise ImproperlyConfigured("CREDENTIALS_DIRECTORY must be configured for production settings.")
credential_settings["AUTH_ADFS"] = AUTH_ADFS | credential_settings["AUTH_ADFS"]
globals().update(credential_settings)

DEBUG = False

LOGGING = deepcopy(LOGGING)
LOGGING["root"]["level"] = "INFO"
LOGGING["handlers"]["file"]["level"] = "INFO"
LOGGING["handlers"]["htmx_file"]["level"] = "INFO"
LOGGING["handlers"]["file_info"]["level"] = "INFO"
LOGGING["handlers"]["file_debug"]["level"] = "INFO"
LOGGING["loggers"]["django_auth_adfs"]["level"] = "INFO"
LOGGING["loggers"]["celery_tasks"]["level"] = "INFO"
LOGGING["loggers"]["htmx_views.views"]["level"] = "INFO"

SECURE_HSTS_SECONDS = 3600
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_INCLUDE_SUBDOMAINS = True


# ##### APPLICATION CONFIGURATION #########################

INSTALLED_APPS = DEFAULT_APPS
