"""Tests for the student summary views."""

# Python imports
from tempfile import TemporaryDirectory

# Django imports
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings

# external imports
import pandas as pd

# app imports
from accounts.models import Cohort
from accounts.views import CohortScoresOverview
from minerva.models import Module, TestCategory as MinervaTestCategory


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


@override_settings(ROOT_URLCONF="accounts.urls")
class CohortScoresOverviewTests(TestCase):
    """Verify the score overview handles unavailable score exports."""

    @classmethod
    def setUpTestData(cls):
        """Create a staff member who can access the score overview."""
        cls.staff = get_user_model().objects.create_user(
            username="scores-staff",
            number=991002,
            is_staff=True,
        )

    def setUp(self):
        """Use an isolated media directory for generated score exports."""
        self.media_directory = TemporaryDirectory()
        self.media_override = override_settings(MEDIA_ROOT=self.media_directory.name)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.client.force_login(self.staff)

    def test_missing_date_column_provides_no_plot_data(self):
        """Provide an empty plot context when a score export has no dated rows."""
        cohort = Cohort.objects.create(name="202627")
        module = Module.objects.create(
            uuid="scores-summary-module",
            code="PHAS1000",
            name="Score Summary Test Module",
            year=cohort,
        )
        category = MinervaTestCategory.objects.create(
            module=module,
            text="Coursework",
            category_id="scores-summary-category",
            dashboard_plot=True,
            label="Coursework",
        )
        category.xlsx.parent.mkdir(parents=True)
        pd.DataFrame({"Student": [self.staff.number], "Score": [85]}).to_excel(category.xlsx, index=False)

        request = RequestFactory().get("/tools/scores_summary/")
        request.user = self.staff
        view = CohortScoresOverview()
        view.setup(request)
        view.kwargs = {}
        context = view.get_context_data()

        self.assertIsNone(context["plot"])

    def test_dated_scores_still_provide_plot_data(self):
        """Retain the summary plot when a score export has sufficient dated scores."""
        cohort = Cohort.objects.create(name="202728")
        module = Module.objects.create(
            uuid="scores-summary-dated-module",
            code="PHAS1001",
            name="Dated Score Summary Test Module",
            year=cohort,
        )
        category = MinervaTestCategory.objects.create(
            module=module,
            text="Coursework",
            category_id="scores-summary-dated-category",
            dashboard_plot=True,
            label="Coursework",
        )
        category.xlsx.parent.mkdir(parents=True)
        pd.DataFrame(
            {
                "Date": ["2026-11-06"],
                "991010": [55],
                "991011": [65],
                "991012": [75],
                "991013": [85],
            }
        ).to_excel(category.xlsx, index=False)

        request = RequestFactory().get("/tools/scores_summary/")
        request.user = self.staff
        view = CohortScoresOverview()
        view.setup(request)
        view.kwargs = {}
        context = view.get_context_data()

        self.assertIsNotNone(context["plot"])
