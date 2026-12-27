"""ADFS and API authentication for PHAS VITALS."""

# Python imports
import hashlib
import hmac
import json
import logging
import os
from json import JSONDecodeError

# Django imports
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model

# external imports
import requests
from django_auth_adfs import signals as signals
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

# app imports
from phas_vitals import celery_app

from .adfs import LeedsAdfsBaseBackend as SharedLeedsAdfsBackend
from .models import APIKey

update_account = celery_app.signature("accounts.tasks.update_user_from_graph")
logger = logging.getLogger("django_auth_adfs")
logger_drf = logging.getLogger("drf_authentication")


class LeedsAdfsBaseBackend(SharedLeedsAdfsBackend):
    """Require active accounts and refresh their Graph details in Celery."""

    require_active_account = True
    validate_account_before_save = False

    def update_user_attributes(self, user, claims, claim_mapping=None):
        """Update the user account with task that calls MS Graph.

        Parameters:
            user : Account
                Account object of user logging in.
            claims : dict
                Oauth2 claims about the user account.
            claim_mapping : dict,None, optional
                Optional mapping of claim values to user attributes. The default is None.

        Obtains the correct on-behalf-of token and then hands to Celery taks in the accounts app that
        actually talks to the MS Graph API to update the user account object.
        """
        obo_access_token = self.get_obo_access_token(self.access_token)
        logger.debug(f"Calling account.update_user_from_graph task with {user.pk} - {user.username}")
        update_account.delay(user.pk, obo_access_token)
        logger.debug("User update taks dispatched")


class HMACAuthentication(BaseAuthentication):
    """Implements an HMAC signature based token authentication scheme for Django REST Framework."""

    keyword = "HMAC"

    @staticmethod
    def _parse_credentials(auth_value):
        """Split optional key identifier from the provided HMAC credentials."""
        key_identifier = None
        signature = auth_value
        if ":" in auth_value:
            key_identifier, signature = auth_value.split(":", 1)
            key_identifier = key_identifier.strip() or None
        return key_identifier, signature.strip()

    @staticmethod
    def _key_bytes(key_obj):
        """Return a bytes representation of a stored API key."""
        return key_obj.key_bytes()

    def authenticate(self, request):
        """Check whether the request Authorization header matches the payload."""
        auth_header = request.headers.get("Authorization", "")
        if not auth_header:
            logger_drf.debug("No Authorization header on request to DRF endpoint %s", request.path)
            return None  # No attempt to authenticate
        if not auth_header.startswith(self.keyword + " "):
            logger_drf.debug("Authorization header does not use HMAC authentication for %s", request.path)
            return None  # No attempt to authenticate

        provided_signature = auth_header[len(self.keyword) + 1 :].strip()
        if not provided_signature:
            raise AuthenticationFailed("Missing HMAC signature")
        key_identifier, provided_signature = self._parse_credentials(provided_signature)
        if not provided_signature:
            raise AuthenticationFailed("Missing HMAC signature")

        payload = request.body
        if django_settings.DEBUG:
            logger_drf.debug(
                "Processing HMAC authentication for %s (signature prefix %s..., %s payload bytes)",
                request.path,
                provided_signature[:8],
                len(payload),
            )

        try:
            payload_data = json.loads(payload)
        except JSONDecodeError as exc:
            logger_drf.warning("Badly encoded JSON payload for HMAC authentication.")
            raise AuthenticationFailed("Failed to decode JSON payload") from exc
        except (TypeError, ValueError) as exc:
            logger_drf.warning("Invalid payload for HMAC authentication.")
            raise AuthenticationFailed("Invalid JSON payload") from exc

        username = payload_data.get("student")
        if not username:
            raise AuthenticationFailed("HMAC payload does not identify a student")

        candidate_keys = APIKey.objects.filter(is_active=True, purpose=APIKey.Purpose.FEEDBACK)
        if key_identifier:
            candidate_keys = candidate_keys.filter(identifier=key_identifier)

        for key_obj in candidate_keys:
            try:
                key_bytes = self._key_bytes(key_obj)
            except (TypeError, ValueError) as exc:
                logger_drf.warning("Stored HMAC key %s is not valid and was skipped.", key_obj.pk)
                if django_settings.DEBUG:
                    logger_drf.debug("Invalid stored HMAC key error for key %s: %r", key_obj.pk, exc)
                continue

            computed = hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()
            if hmac.compare_digest(computed, provided_signature):
                if not key_obj.is_active:
                    logger_drf.warning("Call made to DRF endpoint with inactive HMAC key %s", key_obj.pk)
                    raise AuthenticationFailed("Deactivated key used for HMAC signature")

                user = get_user_model().objects.filter(username=username).first()
                if user is None:
                    logger_drf.warning("Valid HMAC signature supplied for unknown user %s", username)
                    raise AuthenticationFailed("HMAC payload identifies an unknown user")
                if not user.is_active:
                    logger_drf.warning("Valid HMAC signature supplied for inactive user %s", username)
                    raise AuthenticationFailed("HMAC payload identifies an inactive user")

                logger_drf.info("Authenticated DRF endpoint with HMAC token for user %s", user.username)
                setattr(user, "hmac_authenticated", True)
                return (user, None)

        if key_identifier:
            logger_drf.warning(
                "Invalid or outdated HMAC signature supplied for %s using key identifier %s",
                request.path,
                key_identifier,
            )
        else:
            logger_drf.warning("Invalid or outdated HMAC signature supplied for %s", request.path)
        raise AuthenticationFailed("Invalid HMAC signature")


def send_hmac_signed_request(payload, url=None, secret_key=None, headers=None, key_identifier=None, timeout=30):
    """Sends a POST request with HMAC authentication.

    Args:
        url (str): The endpoint URL.
        payload (dict): The JSON payload to send.
        secret_key (str): Hex-encoded or raw bytes secret key.
        headers (dict): Optional additional headers.
        key_identifier (str): Optional public key identifier to send with the signature.
        timeout (float): Timeout in seconds for the outgoing HTTP request.

    Returns:
        requests.Response: The response object.
    """
    if secret_key is None:
        secret_key = os.environ.get("PHAS_API_KEY")
    if not secret_key:
        raise ValueError("No HMAC secret key provided")

    # Serialize payload deterministically
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")

    # Ensure key is bytes
    key_bytes = bytes.fromhex(secret_key) if isinstance(secret_key, str) and len(secret_key) == 128 else secret_key
    if isinstance(key_bytes, str):
        key_bytes = key_bytes.encode("utf-8")

    # Compute HMAC signature
    signature = hmac.new(key_bytes, body, hashlib.sha256).hexdigest()
    authorization = f"HMAC {signature}"
    if key_identifier:
        authorization = f"HMAC {key_identifier}:{signature}"

    # Prepare headers
    auth_headers = {
        "Content-Type": "application/json",
        "Authorization": authorization,
        "User-Agent": "phas-vitals",
        "Accept": "application/json",
    }
    if headers:
        auth_headers.update(headers)

    # Send request
    response = requests.post(url, data=body, headers=auth_headers, timeout=timeout)
    return response
