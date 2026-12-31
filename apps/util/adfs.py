"""Leeds ADFS backend shared by the teaching sites.

This copy of the backend from phas3000 ships with VITALs so deployments can
load the authentication backend from a standalone checkout.
"""

import logging

# Django imports
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

from django_auth_adfs import signals
from django_auth_adfs.backend import AdfsAuthCodeBackend
from django_auth_adfs.config import provider_config, settings


class LeedsAdfsBaseBackend(AdfsAuthCodeBackend):
    """Authenticate an existing local account and refresh its details."""

    log = logging.getLogger("django_auth_adfs")
    require_active_account = False
    validate_account_before_save = True
    allow_empty_employee_id = False

    def process_access_token(self, access_token, adfs_response=None):
        """Process validated claims for a local account."""
        if not access_token:
            raise PermissionDenied

        claims = self.validate_access_token(access_token)
        if not claims:
            raise PermissionDenied
        if claims.get("tid") != settings.TENANT_ID:  # Definitely block guest access
            self.log.info("Guest user denied")
            raise PermissionDenied

        self.access_token = access_token
        self.claims = claims

        groups = self.process_user_groups(claims, access_token)
        user = self.create_user(claims)
        self.update_user_attributes(user, claims)
        self.update_user_groups(user, groups)
        self.update_user_flags(user, claims, groups)

        signals.post_authenticate.send(sender=self, user=user, claims=claims, adfs_response=adfs_response)

        if self.validate_account_before_save:
            user.full_clean()
        user.save()
        return user

    def process_user_groups(self, claims, access_token):
        """Leave directory group membership out of the sign-in flow."""
        self.log.debug("Call to process_user_groups")
        return []

    def create_user(self, claims):
        """Find the existing account identified by the username claim."""
        username_claim = settings.USERNAME_CLAIM
        usermodel = get_user_model()
        if not claims.get(username_claim):
            self.log.error(f"User claim's doesn't have the claim '{username_claim}' in his claims: {claims}")
            raise PermissionDenied

        # The claim contains a full email address, while the account stores the username.
        username = claims[username_claim].split("@")[0].strip()
        userdata = {usermodel.USERNAME_FIELD: username}

        try:
            user = usermodel.objects.get(**userdata)
        except usermodel.DoesNotExist:  # No on the fly user creation here
            self.log.debug(f"User '{username}' doesn't exist and creating users is disabled.")
            raise PermissionDenied
        if self.require_active_account and not user.is_active:
            self.log.debug(f"User '{username}' is inactive.")
            raise PermissionDenied
        if not user.password:
            user.set_unusable_password()
        return user

    # https://github.com/snok/django-auth-adfs/issues/241
    def update_user_attributes(self, user, claims, claim_mapping=None):
        """Refresh the employee ID and add groups for existing local staff flags."""
        obo_access_token = self.get_obo_access_token(self.access_token)
        url = "https://graph.microsoft.com/v1.0/me?$select=employeeId"

        headers = {"Authorization": "Bearer {}".format(obo_access_token)}
        response = provider_config.session.get(url, headers=headers, timeout=30, verify=False)

        if response.status_code in [400, 401]:
            self.log.error(f"MS Graph server returned an error: {response.json()['message']}")
            raise PermissionDenied

        if response.status_code != 200:
            self.log.error("Unexpected MS Graph response: {response.content.decode()}")
            raise PermissionDenied

        payload = response.json()
        employee_id = payload["employeeId"]
        if employee_id or not self.allow_empty_employee_id:
            user.number = int(employee_id)
        # Fix groups
        if user.is_superuser and user.groups.filter(name="super_users").count() == 0:
            try:
                user.groups.add(Group.objects.get(name="super_user"))
            except ObjectDoesNotExist:  # missing group
                pass
        if user.is_staff and user.groups.filter(name="Instructor").count() == 0:
            try:
                user.groups.add(Group.objects.get(name="Instructor"))
            except ObjectDoesNotExist:  # Missing group
                pass

        user.save()

    def update_user_groups(self, user, claim_groups):
        """Log the request and leave local group memberships unchanged."""
        self.log.debug(f"Groups update requested for {user} with {claim_groups}")

    def update_user_flags(self, user, claims, claim_groups):
        """Log the request and leave local user flags unchanged."""
        self.log.debug(f"User flags update requested for {user} with {claim_groups}")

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
            self.log.error("MS Graph server returned an error: %s", response.json()["message"])
            raise PermissionDenied

        if response.status_code != 200:
            self.log.error("Unexpected MS Graph response: %s", response.content.decode())
            raise PermissionDenied

        claim_groups = []
        for group_data in response.json()["value"]:
            if group_data["displayName"] is None:
                self.log.error(
                    "The application does not have the required permission to read user groups from "
                    "MS Graph (GroupMember.Read.All)"
                )
                raise PermissionDenied

            claim_groups.append(group_data["displayName"])
        return claim_groups
