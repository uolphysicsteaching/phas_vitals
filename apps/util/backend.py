"""Subclass the standard django_auth_adfs backend for our purposes."""

# Python imports
import hashlib
import hmac
import logging
import math
import os
from json import JSONDecodeError

# Django imports
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

# external imports
import jsondatetime as json
import requests
from django_auth_adfs import signals
from django_auth_adfs.backend import AdfsAuthCodeBackend
from django_auth_adfs.config import provider_config, settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

# app imports
from phas_vitals import celery_app

# app imports
from .models import APIKey

update_account = celery_app.signature("accounts.tasks.update_user_from_graph")
logger = logging.getLogger("django_auth_adfs")
logger_drf = logging.getLogger("drf_authentication")


class LeedsAdfsBaseBackend(AdfsAuthCodeBackend):
    """Subclass of AdfsAuthCodeBackend to customise user creation."""

    @staticmethod
    def _normalise_activity_score(user):
        """Replace an invalid derived activity score with its no-data value."""
        if user.activity_score is not None and not math.isfinite(user.activity_score):
            logger.warning("Replacing invalid activity score during authentication for account %s.", user.pk)
            user.activity_score = None

    def process_access_token(self, access_token, adfs_response=None):
        """Check the user is ok by getting the Account object."""
        if not access_token:
            raise PermissionDenied

        claims = self.validate_access_token(access_token)
        if not claims:
            raise PermissionDenied
        if claims.get("tid") != settings.TENANT_ID:  # Definitely block guest access
            logger.info("Guest user denied")
            raise PermissionDenied

        self.access_token = access_token
        self.claims = claims

        groups = self.process_user_groups(claims, access_token)
        user = self.create_user(claims)
        self.update_user_attributes(user, claims)
        self.update_user_groups(user, groups)
        self.update_user_flags(user, claims, groups)

        signals.post_authenticate.send(sender=self, user=user, claims=claims, adfs_response=adfs_response)

        self._normalise_activity_score(user)
        user.full_clean()
        user.save()
        return user

    def process_user_groups(self, claims, access_token):
        """Check the user groups are in the claim or pulls them from MS Graph if applicable.

        Args:
            claims (dict): claims from the access token
            access_token (str): Used to make an OBO authentication request if
            groups must be obtained from Microsoft Graph

        Returns:
            groups (list): Groups the user is a member of, taken from the access token or MS Graph
        """
        groups = []
        logger.debug("Call to process_user_groups")
        return groups

    def create_user(self, claims):
        """Create the user if it doesn't exist yet.

        Args:
            claims (dict): claims from the access token

        Returns:
            django.contrib.auth.models.User: A Django user
        """
        # Get the lookup detils for the user
        username_claim = settings.USERNAME_CLAIM
        usermodel = get_user_model()
        if not claims.get(username_claim):
            logger.error(f"User claim's doesn't have the claim '{username_claim}' in his claims: {claims}")
            raise PermissionDenied

        # The username claim we're getting back is aq full email address, but we just want the userid part
        username = claims[username_claim].split("@")[0].strip()
        userdata = {usermodel.USERNAME_FIELD: username}

        try:
            user = usermodel.objects.get(**userdata)
            if not user.is_active:
                raise PermissionDenied
        except (usermodel.DoesNotExist, PermissionDenied):  # No on the fly user creation here
            logger.debug(f"User '{username}' doesn't exist or is inactive and creating users is disabled.")
            raise PermissionDenied
        if not user.password:
            user.set_unusable_password()
        return user

    # https://github.com/snok/django-auth-adfs/issues/241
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

    def update_user_groups(self, user, claim_groups):
        """Stub method that eventually should do ldap lookup."""
        logger.debug(f"Groups update requested for {user} with {claim_groups}")

    def update_user_flags(self, user, claims, claim_groups):
        """Stub to update User flag that eventually should be an ldap lookup."""
        logger.debug(f"User flags update requested for {user} with {claim_groups}")

    def get_group_memberships_from_ms_graph(self, obo_access_token):
        """Look up a users group membership from the MS Graph API.

        Args:
            obo_access_token (str): Access token obtained from the OBO authorization endpoint

        Returns:
            claim_groups (list): List of the users group memberships
        """
        graph_url = "https://{}/v1.0/me/transitiveMemberOf/microsoft.graph.group".format(
            provider_config.msgraph_endpoint
        )
        headers = {"Authorization": "Bearer {}".format(obo_access_token)}
        response = provider_config.session.get(graph_url, headers=headers, timeout=settings.TIMEOUT)
        # 200 = valid token received
        # 400 = 'something' is wrong in our request
        if response.status_code in [400, 401]:
            logger.error("MS Graph server returned an error: %s", response.json()["message"])
            raise PermissionDenied

        if response.status_code != 200:
            logger.error("Unexpected MS Graph response: %s", response.content.decode())
            raise PermissionDenied

        claim_groups = []
        for group_data in response.json()["value"]:
            if group_data["displayName"] is None:
                logger.error(
                    "The application does not have the required permission to read user groups from "
                    "MS Graph (GroupMember.Read.All)"
                )
                raise PermissionDenied

            claim_groups.append(group_data["displayName"])
        return claim_groups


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

        if key_identifier:
            candidate_keys = APIKey.objects.filter(is_active=True, identifier=key_identifier)
        else:
            candidate_keys = APIKey.objects.filter(is_active=True)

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
