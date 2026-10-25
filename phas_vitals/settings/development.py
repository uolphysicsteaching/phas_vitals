# Django imports
from django.core.exceptions import ImproperlyConfigured

# app imports
from .common import *  # NOQA  pylint: disable=unused-import,wildcard-import
from .credentials import load_credential_settings

credential_settings = load_credential_settings()
if credential_settings is None:
    raise ImproperlyConfigured("CREDENTIALS_DIRECTORY must be configured for development settings.")
credential_settings["AUTH_ADFS"] = AUTH_ADFS | credential_settings["AUTH_ADFS"]
globals().update(credential_settings)

# uncomment the following line to include i18n
# from .i18n import *


# ##### DEBUG CONFIGURATION ###############################
DEBUG = False

# allow all hosts during development
ALLOWED_HOSTS = ["*"]

# adjust the minimal login
# LOGIN_URL = "core_login"
# LOGIN_REDIRECT_URL = "/"
# LOGOUT_REDIRECT_URL = "core_login"


# ##### APPLICATION CONFIGURATION #########################

INSTALLED_APPS = DEFAULT_APPS
