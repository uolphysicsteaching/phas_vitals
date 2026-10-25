"""Tests for the student summary views."""

# Django imports
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings


@override_settings(ROOT_URLCONF="accounts.urls")
class StudentSummaryPageViewTests(TestCase):
    """Verify the request and category boundaries for dashboard partials."""

    @classmethod
    def setUpTestData(cls):
        """Create a staff account that may access student summary views."""
        cls.staff = get_user_model().objects.create_user(
            username="summary-staff",
            number=991001,
            is_staff=True,
        )

    def setUp(self):
        """Authenticate the staff account for each request."""
        self.client.force_login(self.staff)

    def summary_url(self, category):
        """Return the partial URL for a student summary category."""
        return f"/detail/{self.staff.number}/{category}/"

    def test_non_htmx_request_returns_no_content(self):
        """Return no partial content when the request does not come from HTMX."""
        response = self.client.get(self.summary_url("dashboard"))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")

    def test_unauthenticated_non_htmx_request_still_requires_login(self):
        """Apply access control before returning an empty non-HTMX response."""
        self.client.logout()

        response = self.client.get(self.summary_url("dashboard"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_htmx_request_for_unknown_category_returns_not_found(self):
        """Reject an HTMX request for a category unavailable to the student."""
        response = self.client.get(
            self.summary_url("unknown"),
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="unknown",
        )

        self.assertEqual(response.status_code, 404)

    def test_htmx_request_for_dashboard_returns_partial(self):
        """Render the dashboard partial for a valid HTMX request."""
        response = self.client.get(
            self.summary_url("dashboard"),
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="dashboard",
        )

        self.assertEqual(response.status_code, 200)
