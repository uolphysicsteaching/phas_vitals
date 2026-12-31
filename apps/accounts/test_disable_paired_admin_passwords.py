"""Verify the password removal command only writes to eligible admin accounts."""

from io import StringIO

from django.contrib.auth import authenticate
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings

from .models import Account

COMMAND = "disable_paired_admin_passwords"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class TestDisablePairedAdminPasswords(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.group = Group.objects.create(name="Has_Admins")
        cls.actor = Account.objects.create_user(username="tutor", number=101, password="regular-password")
        cls.actor.groups.add(cls.group)
        cls.admin = Account.objects.create_superuser(username="admin_tutor", number=201, password="admin-password")

    def test_default_previews_the_pairs_without_disabling_the_password(self):
        stdout = StringIO()

        call_command(COMMAND, stdout=stdout)

        self.admin.refresh_from_db()
        self.assertTrue(self.admin.has_usable_password())
        self.assertIn("Would disable password: tutor -> admin_tutor", stdout.getvalue())
        self.assertIn("Dry run", stdout.getvalue())

    def test_apply_disables_only_admin_accounts_with_eligible_regular_accounts(self):
        legacy_group = Group.objects.create(name="Has_Admin")
        regular = Account.objects.create_user(username="legacy", number=102)
        regular.groups.add(legacy_group)
        legacy_admin = Account.objects.create_superuser(
            username="admin_legacy", number=202, password="legacy-password"
        )

        ineligible = Account.objects.create_user(username="no_group", number=103)
        inactive = Account.objects.create_user(username="inactive", number=104, is_active=False)
        inactive.groups.add(self.group)
        self.admin.groups.add(self.group)
        actor_with_wrong_target = Account.objects.create_user(username="wrong_target", number=105)
        actor_with_wrong_target.groups.add(self.group)
        actor_with_no_target = Account.objects.create_user(username="missing_target", number=106)
        actor_with_no_target.groups.add(self.group)
        protected_accounts = [
            Account.objects.create_superuser(username="admin_orphan", number=203, password="orphan-password"),
            Account.objects.create_superuser(username="emergency", number=204, password="emergency-password"),
            Account.objects.create_superuser(
                username=f"admin_{ineligible.username}", number=205, password="no-group-password"
            ),
            Account.objects.create_superuser(
                username=f"admin_{inactive.username}", number=206, password="inactive-actor-password"
            ),
            Account.objects.create_superuser(username="admin_admin_tutor", number=207, password="superuser-password"),
            Account.objects.create_user(username="admin_wrong_target", number=208, password="regular-target-password"),
        ]
        original_passwords = {account.pk: account.password for account in [self.actor, *protected_accounts]}
        stdout = StringIO()

        self.assertEqual(authenticate(username=self.admin.username, password="admin-password"), self.admin)
        call_command(COMMAND, apply=True, stdout=stdout)

        for admin in (self.admin, legacy_admin):
            admin.refresh_from_db()
            self.assertFalse(admin.has_usable_password())
        self.assertIsNone(authenticate(username=self.admin.username, password="admin-password"))
        self.assertEqual(
            dict(Account.objects.filter(pk__in=original_passwords).values_list("pk", "password")),
            original_passwords,
        )
        self.assertIn("Disabled password for 2 paired admin account(s).", stdout.getvalue())

    def test_rerunning_does_not_replace_an_unusable_password(self):
        call_command(COMMAND, apply=True, stdout=StringIO())
        self.admin.refresh_from_db()
        unusable_password = self.admin.password
        stdout = StringIO()

        call_command(COMMAND, apply=True, stdout=stdout)

        self.admin.refresh_from_db()
        self.assertEqual(self.admin.password, unusable_password)
        self.assertIn("1 already unusable", stdout.getvalue())
