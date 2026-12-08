"""Tests for credentials-directory settings loading."""

# Python imports
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

# Django imports
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

# app imports
from .credentials import CREDENTIALS_FILENAME, load_credential_settings


def credential_settings():
    """Return a complete non-production credential settings document."""
    return {
        "API_KEY_ENCRYPTION_KEY": "test-encryption-key",
        "AUTH_ADFS": {
            "AUDIENCE": "test-audience",
            "CLAIM_MAPPING": {"email": "email"},
            "CLIENT_ID": "test-client-id",
            "CLIENT_SECRET": "test-client-secret",
            "GROUPS_CLAIM": "roles",
            "MIRROR_GROUPS": False,
            "RELYING_PARTY_ID": "test-relying-party",
            "TENANT_ID": "test-tenant",
            "USERNAME_CLAIM": "upn",
        },
        "CELERY_BROKER_URL": "memory://",
        "DATABASES": {
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "HOST": "",
                "NAME": ":memory:",
                "PASSWORD": "test-password",
                "PORT": "",
                "USER": "test-user",
            }
        },
        "SAS_DATA": {"CONTAINER": "test-container", "TOKEN": "test-token", "URL": "https://example.invalid/"},
        "SECRET_KEY": "test-django-secret-key",
        "SERVICE_USER": {"password": "test-password", "username": "test-user"},
    }


class CredentialSettingsTests(SimpleTestCase):
    """Test loading configuration from a credential directory."""

    def _write_credentials(self, directory, settings=None):
        """Write a credential settings document to a temporary directory."""
        path = Path(directory) / CREDENTIALS_FILENAME
        path.write_text(json.dumps(settings or credential_settings()), encoding="utf-8")
        return path

    def _subprocess_environment(self, credentials_directory):
        """Build an environment for an isolated settings-module import."""
        environment = os.environ | {"CREDENTIALS_DIRECTORY": str(credentials_directory)}
        environment.pop("DJANGO_SETTINGS_MODULE", None)
        return environment

    def test_unset_credential_directory_preserves_transition_fallback(self):
        """Return ``None`` only when the environment variable is absent."""
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(load_credential_settings())

    def test_complete_absolute_directory_loads_settings(self):
        """Load a validated JSON settings document from an absolute directory."""
        with TemporaryDirectory() as directory:
            self._write_credentials(directory)
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                settings = load_credential_settings()

        self.assertEqual(settings["SECRET_KEY"], "test-django-secret-key")
        self.assertEqual(settings["DATABASES"]["default"]["PASSWORD"], "test-password")

    def test_runtime_settings_fail_when_directory_is_unset(self):
        """Require an explicit credential directory after removal of legacy settings secrets."""
        environment = os.environ.copy()
        environment.pop("CREDENTIALS_DIRECTORY", None)
        environment.pop("DJANGO_SETTINGS_MODULE", None)
        result = subprocess.run(
            [sys.executable, "-c", "import phas_vitals.settings.production"],
            cwd=Path(__file__).resolve().parents[2],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CREDENTIALS_DIRECTORY", result.stderr)

    def test_configured_invalid_directory_never_falls_back(self):
        """Reject empty, relative, and missing credential directories."""
        for directory in ("", "relative-credentials", "/tmp/missing-credentials-directory"):
            with (
                self.subTest(directory=directory),
                patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True),
            ):
                with self.assertRaises(ImproperlyConfigured):
                    load_credential_settings()

    def test_incomplete_or_malformed_documents_fail_closed(self):
        """Reject malformed and partial settings instead of using repository secrets."""
        with TemporaryDirectory() as directory:
            credentials_path = Path(directory) / CREDENTIALS_FILENAME
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                credentials_path.write_text("not-json", encoding="utf-8")
                with self.assertRaises(ImproperlyConfigured):
                    load_credential_settings()

                settings = credential_settings()
                settings.pop("SECRET_KEY")
                self._write_credentials(directory, settings)
                with self.assertRaises(ImproperlyConfigured):
                    load_credential_settings()

    def test_invalid_nested_credential_values_fail_closed(self):
        """Reject invalid nested values before Django or its integrations start using them."""
        invalid_settings = (
            ("AUTH_ADFS", "CLAIM_MAPPING", "not-a-mapping"),
            ("SAS_DATA", "TOKEN", None),
            ("SERVICE_USER", "password", []),
            ("DATABASES", "default", None),
        )
        with (
            TemporaryDirectory() as directory,
            patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True),
        ):
            for section, key, value in invalid_settings:
                with self.subTest(section=section, key=key):
                    settings = credential_settings()
                    if section == "DATABASES":
                        settings[section][key] = value
                    else:
                        settings[section][key] = value
                    self._write_credentials(directory, settings)
                    with self.assertRaises(ImproperlyConfigured):
                        load_credential_settings()

                settings = credential_settings()
                settings["SAS_DATA"].pop("TOKEN")
                self._write_credentials(directory, settings)
                with self.assertRaises(ImproperlyConfigured):
                    load_credential_settings()

    def test_production_and_development_use_directory_credentials(self):
        """Initialise both runtime settings modules without importing repository secrets."""
        command = (
            "from phas_vitals.settings import {module} as settings; "
            "assert settings.SECRET_KEY == 'test-django-secret-key'; "
            "assert settings.DATABASES['default']['PASSWORD'] == 'test-password'"
        )
        with TemporaryDirectory() as directory:
            self._write_credentials(directory)
            environment = self._subprocess_environment(directory)
            for module in ("production", "development"):
                with self.subTest(module=module):
                    result = subprocess.run(
                        [sys.executable, "-c", command.format(module=module)],
                        cwd=Path(__file__).resolve().parents[2],
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_runtime_settings_fail_when_configured_directory_is_missing(self):
        """Fail initialisation rather than importing repository secrets after a lookup failure."""
        with TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-c", "import phas_vitals.settings.production"],
                cwd=Path(__file__).resolve().parents[2],
                env=self._subprocess_environment(Path(directory) / "missing"),
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CREDENTIALS_DIRECTORY", result.stderr)
