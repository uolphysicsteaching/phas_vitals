"""Load production credentials from a systemd-provided directory."""

# Python imports
import json
import os
from collections.abc import Mapping
from pathlib import Path

# Django imports
from django.core.exceptions import ImproperlyConfigured

CREDENTIALS_FILENAME = "settings.json"
_REQUIRED_SETTINGS = {
    "API_KEY_ENCRYPTION_KEY": str,
    "AUTH_ADFS": Mapping,
    "CELERY_BROKER_URL": str,
    "DATABASES": Mapping,
    "SAS_DATA": Mapping,
    "SECRET_KEY": str,
    "SERVICE_USER": Mapping,
}
_REQUIRED_NESTED_SETTINGS = {
    "AUTH_ADFS": {
        "AUDIENCE",
        "CLAIM_MAPPING",
        "CLIENT_ID",
        "CLIENT_SECRET",
        "GROUPS_CLAIM",
        "MIRROR_GROUPS",
        "RELYING_PARTY_ID",
        "TENANT_ID",
        "USERNAME_CLAIM",
    },
    "DATABASES": {"default"},
    "SAS_DATA": {"CONTAINER", "TOKEN", "URL"},
    "SERVICE_USER": {"password", "username"},
}
_REQUIRED_DATABASE_SETTINGS = {"ENGINE", "HOST", "NAME", "PASSWORD", "PORT", "USER"}
_REQUIRED_AUTH_ADFS_STRING_SETTINGS = {
    "AUDIENCE",
    "CLIENT_ID",
    "CLIENT_SECRET",
    "GROUPS_CLAIM",
    "RELYING_PARTY_ID",
    "TENANT_ID",
    "USERNAME_CLAIM",
}
_REQUIRED_SAS_DATA_STRING_SETTINGS = {"CONTAINER", "TOKEN", "URL"}
_REQUIRED_SERVICE_USER_STRING_SETTINGS = {"password", "username"}
_REQUIRED_DATABASE_STRING_SETTINGS = {"ENGINE", "NAME", "PASSWORD", "USER"}


def load_credential_settings():
    """Return credential-backed settings, or ``None`` when no directory is configured.

    Raises:
        ImproperlyConfigured: If configured credential storage is unsafe or incomplete.
    """
    directory_value = os.environ.get("CREDENTIALS_DIRECTORY")
    if directory_value is None:
        return None
    if not directory_value:
        raise ImproperlyConfigured("CREDENTIALS_DIRECTORY must name an absolute readable directory.")

    credentials_directory = Path(directory_value)
    if not credentials_directory.is_absolute():
        raise ImproperlyConfigured("CREDENTIALS_DIRECTORY must name an absolute readable directory.")
    try:
        credentials_directory = credentials_directory.resolve(strict=True)
        if not credentials_directory.is_dir():
            raise ImproperlyConfigured("CREDENTIALS_DIRECTORY must name an absolute readable directory.")
        credentials_path = credentials_directory / CREDENTIALS_FILENAME
        if not credentials_path.is_file():
            raise ImproperlyConfigured(f"Credential file {credentials_path} must be a regular readable file.")
        contents = credentials_path.read_text(encoding="utf-8")
    except OSError as error:
        raise ImproperlyConfigured("Could not read credential settings from CREDENTIALS_DIRECTORY.") from error

    try:
        settings = json.loads(contents)
    except json.JSONDecodeError as error:
        raise ImproperlyConfigured("Credential settings must be valid JSON.") from error
    _validate_settings(settings)
    return settings


def _validate_settings(settings):
    """Validate a complete credential settings document before it is applied."""
    if not isinstance(settings, dict):
        raise ImproperlyConfigured("Credential settings must be a JSON object.")

    setting_names = set(settings)
    required_names = set(_REQUIRED_SETTINGS)
    missing_names = required_names - setting_names
    unexpected_names = setting_names - required_names
    if missing_names or unexpected_names:
        details = []
        if missing_names:
            details.append(f"missing: {', '.join(sorted(missing_names))}")
        if unexpected_names:
            details.append(f"unexpected: {', '.join(sorted(unexpected_names))}")
        raise ImproperlyConfigured(f"Credential settings have {'; '.join(details)}.")

    for name, expected_type in _REQUIRED_SETTINGS.items():
        value = settings[name]
        if not isinstance(value, expected_type) or (isinstance(value, str) and not value):
            raise ImproperlyConfigured(f"Credential setting {name} is invalid or empty.")

    for name, required_names in _REQUIRED_NESTED_SETTINGS.items():
        missing_names = required_names - set(settings[name])
        if missing_names:
            missing = ", ".join(sorted(missing_names))
            raise ImproperlyConfigured(f"Credential setting {name} is missing: {missing}.")

    database = settings["DATABASES"]["default"]
    if not isinstance(database, Mapping):
        raise ImproperlyConfigured("Credential setting DATABASES.default must be an object.")
    missing_names = _REQUIRED_DATABASE_SETTINGS - set(database)
    if missing_names:
        missing = ", ".join(sorted(missing_names))
        raise ImproperlyConfigured(f"Credential setting DATABASES.default is missing: {missing}.")

    _validate_required_strings("AUTH_ADFS", settings["AUTH_ADFS"], _REQUIRED_AUTH_ADFS_STRING_SETTINGS)
    _validate_required_strings("SAS_DATA", settings["SAS_DATA"], _REQUIRED_SAS_DATA_STRING_SETTINGS)
    _validate_required_strings("SERVICE_USER", settings["SERVICE_USER"], _REQUIRED_SERVICE_USER_STRING_SETTINGS)
    _validate_required_strings("DATABASES.default", database, _REQUIRED_DATABASE_STRING_SETTINGS)
    if not isinstance(settings["AUTH_ADFS"]["MIRROR_GROUPS"], bool):
        raise ImproperlyConfigured("Credential setting AUTH_ADFS.MIRROR_GROUPS must be a boolean.")

    claim_mapping = settings["AUTH_ADFS"]["CLAIM_MAPPING"]
    if not isinstance(claim_mapping, Mapping) or not claim_mapping:
        raise ImproperlyConfigured("Credential setting AUTH_ADFS.CLAIM_MAPPING must be a non-empty object.")
    _validate_required_strings("AUTH_ADFS.CLAIM_MAPPING", claim_mapping, set(claim_mapping))


def _validate_required_strings(name, values, required_names):
    """Require named mapping values to be non-empty strings."""
    for key in required_names:
        if not isinstance(values[key], str) or not values[key]:
            raise ImproperlyConfigured(f"Credential setting {name}.{key} must be a non-empty string.")
