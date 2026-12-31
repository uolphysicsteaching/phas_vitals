"""Verify the Entra-backed switch to a paired admin account."""

from django.contrib.auth import BACKEND_SESSION_KEY, SESSION_KEY
from django.contrib.auth.models import Group
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Account, ImpersonationLog

ADFS_BACKEND = "util.backend.LeedsAdfsBaseBackend"
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"


@override_settings(AUTHENTICATION_BACKENDS=[ADFS_BACKEND, MODEL_BACKEND], LOGIN_URL="django_auth_adfs:login")
class TestSwitchToAdmin(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = Account.objects.create_user(username="tutor", number=1234, is_staff=True)
        cls.target = Account.objects.create_superuser(username="admin_tutor", number=5678)
        cls.group = Group.objects.create(name="Has_Admins")
        cls.actor.groups.add(cls.group)

    def setUp(self):
        self.url = reverse("core_login")

    def test_guest_is_sent_to_entra(self):
        response = self.client.get(self.url, secure=True)

        self.assertEqual(response.url, f"{reverse('django_auth_adfs:login')}?next={self.url}")

    def test_get_only_shows_confirmation(self):
        self.client.force_login(self.actor, backend=ADFS_BACKEND)

        response = self.client.get(self.url, secure=True)

        self.assertContains(response, "Switch to admin account")
        self.assertContains(response, self.target.username)
        self.assertNotContains(response, 'type="password"')
        self.assertEqual(self.client.session[SESSION_KEY], str(self.actor.pk))
        self.assertFalse(ImpersonationLog.objects.exists())

    def test_post_requires_csrf_and_switches_to_the_paired_account(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.actor, backend=ADFS_BACKEND)
        original_session = browser.session.session_key
        admin_index = reverse("admin:index")
        browser.get(self.url, {"next": admin_index}, secure=True)
        other = Account.objects.create_superuser(username="admin_other", number=6789)

        referer = {"Referer": f"https://testserver{self.url}"}
        self.assertEqual(browser.post(self.url, headers=referer, secure=True).status_code, 403)
        self.assertFalse(ImpersonationLog.objects.exists())
        response = browser.post(
            self.url,
            {"account": other.pk, "next": admin_index},
            headers={**referer, "X-CSRFToken": browser.cookies["csrftoken"].value},
            secure=True,
        )

        self.assertRedirects(response, admin_index, fetch_redirect_response=False)
        session = browser.session
        self.assertNotEqual(session.session_key, original_session)
        self.assertEqual(session[SESSION_KEY], str(self.target.pk))
        self.assertEqual(session[BACKEND_SESSION_KEY], MODEL_BACKEND)
        self.assertLessEqual(session.get_expiry_age(), 3600)
        self.assertFalse(self.target.has_usable_password())
        audit = ImpersonationLog.objects.get()
        self.assertEqual((audit.actor, audit.target), (self.actor, self.target))
        self.assertIsNone(audit.ended_at)
        self.assertEqual(browser.get(admin_index, secure=True).status_code, 200)

        csrf_token = browser.cookies["csrftoken"].value
        browser.post(
            reverse("core_logout"),
            headers={"X-CSRFToken": csrf_token, "Referer": f"https://testserver{admin_index}"},
            secure=True,
        )
        audit.refresh_from_db()
        self.assertIsNotNone(audit.ended_at)
        self.assertNotIn(SESSION_KEY, browser.session)

    def test_membership_is_rechecked_on_confirmation(self):
        self.client.force_login(self.actor, backend=ADFS_BACKEND)
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 200)

        self.actor.groups.remove(self.group)

        self.assertEqual(self.client.post(self.url, secure=True).status_code, 403)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.actor.pk))
        self.assertFalse(ImpersonationLog.objects.exists())

    def test_local_session_cannot_switch_even_with_group_membership(self):
        self.client.force_login(self.actor, backend=MODEL_BACKEND)

        self.assertEqual(self.client.post(self.url, secure=True).status_code, 403)
        self.assertFalse(ImpersonationLog.objects.exists())

    def test_missing_inactive_or_non_superuser_target_cannot_be_used(self):
        self.client.force_login(self.actor, backend=ADFS_BACKEND)
        for changes in (
            {"username": "other", "is_active": True, "is_superuser": True},
            {"username": "admin_tutor", "is_active": False, "is_superuser": True},
            {"username": "admin_tutor", "is_active": True, "is_superuser": False},
        ):
            with self.subTest(changes=changes):
                Account.objects.filter(pk=self.target.pk).update(**changes)
                self.assertEqual(self.client.post(self.url, secure=True).status_code, 403)

        self.assertEqual(self.client.session[SESSION_KEY], str(self.actor.pk))
        self.assertFalse(ImpersonationLog.objects.exists())

    def test_original_group_name_is_supported_and_external_redirect_is_rejected(self):
        self.group.name = "Has_Admin"
        self.group.save(update_fields=["name"])
        self.client.force_login(self.actor, backend=ADFS_BACKEND)

        response = self.client.post(self.url, {"next": "https://example.org/"}, secure=True)

        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.target.pk))

    def test_frontend_return_restores_the_original_entra_session(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.actor, backend=ADFS_BACKEND)
        browser.get(self.url, secure=True)
        browser.post(
            self.url,
            headers={"Referer": f"https://testserver{self.url}", "X-CSRFToken": browser.cookies["csrftoken"].value},
            secure=True,
        )
        self.assertEqual(browser.session[SESSION_KEY], str(self.target.pk))
        admin_session_key = browser.session.session_key
        return_url = reverse("accounts:return_to_regular_account")
        admin_index = reverse("admin:index")
        site_page = reverse("accounts:change_password")
        for url in (site_page, admin_index):
            response = browser.get(url, secure=True)
            self.assertContains(response, "Return to regular account")
            self.assertContains(response, f'action="{return_url}"')

        confirmation = browser.get(return_url, secure=True)
        self.assertContains(confirmation, f"continue as <strong>{self.actor.username}</strong>")
        self.assertContains(confirmation, f'action="{return_url}"')
        self.assertEqual(browser.session.session_key, admin_session_key)
        self.assertEqual(browser.session[SESSION_KEY], str(self.target.pk))
        self.assertIsNone(ImpersonationLog.objects.get().ended_at)

        headers = {"Referer": f"https://testserver{return_url}"}
        self.assertEqual(browser.post(return_url, headers=headers, secure=True).status_code, 403)
        response = browser.post(
            return_url,
            {"account": self.target.pk},
            headers={**headers, "X-CSRFToken": browser.cookies["csrftoken"].value},
            secure=True,
        )

        self.assertRedirects(response, "/", fetch_redirect_response=False)
        session = browser.session
        self.assertNotEqual(session.session_key, admin_session_key)
        self.assertEqual(session[SESSION_KEY], str(self.actor.pk))
        self.assertEqual(session[BACKEND_SESSION_KEY], ADFS_BACKEND)
        self.assertNotIn("impersonation_log_id", session)
        self.assertNotIn("impersonation_actor_auth_hash", session)
        self.assertIsNotNone(ImpersonationLog.objects.get().ended_at)
        self.assertNotContains(browser.get(site_page, secure=True), "Return to regular account")

    def test_direct_admin_session_cannot_use_the_return_action(self):
        self.client.force_login(self.target, backend=MODEL_BACKEND)
        return_url = reverse("accounts:return_to_regular_account")

        self.assertEqual(self.client.get(return_url, secure=True).status_code, 403)
        self.assertEqual(self.client.post(return_url, secure=True).status_code, 403)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.target.pk))
        self.assertNotContains(self.client.get(reverse("admin:index"), secure=True), "Return to regular account")

    def test_return_to_an_inactive_regular_account_ends_the_admin_session(self):
        self.client.force_login(self.actor, backend=ADFS_BACKEND)
        self.client.post(self.url, secure=True)
        Account.objects.filter(pk=self.actor.pk).update(is_active=False)

        response = self.client.post(reverse("accounts:return_to_regular_account"), secure=True)

        self.assertRedirects(response, f"{reverse('django_auth_adfs:login')}?next=/", fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertIsNotNone(ImpersonationLog.objects.get().ended_at)

    def test_return_requires_a_fresh_entra_login_if_the_original_auth_hash_changed(self):
        self.client.force_login(self.actor, backend=ADFS_BACKEND)
        self.client.post(self.url, secure=True)
        self.actor.set_unusable_password()
        self.actor.save(update_fields=["password"])

        response = self.client.post(reverse("accounts:return_to_regular_account"), secure=True)

        self.assertRedirects(response, f"{reverse('django_auth_adfs:login')}?next=/", fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
