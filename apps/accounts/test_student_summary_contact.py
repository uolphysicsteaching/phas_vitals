"""Tests for contact controls on the student summary page."""

# Django imports
from django.test import RequestFactory, TestCase

# external imports
from accounts.models import Account
from accounts.views import StudentSummaryView
from tutorial.models import Tutorial, TutorialAssignment


class StudentSummaryContactTests(TestCase):
    """Verify which dashboard visitors can email the displayed student."""

    @classmethod
    def setUpTestData(cls):
        """Create a student, their tutor, and unrelated staff accounts."""
        cls.student = Account.objects.create_user(
            username="dashboard-student",
            number=993001,
            email="dashboard.student@leeds.ac.uk",
        )
        cls.tutor = Account.objects.create_user(
            username="dashboard-tutor",
            number=993002,
            email="dashboard.tutor@leeds.ac.uk",
            is_staff=True,
        )
        cls.unrelated_staff = Account.objects.create_user(
            username="dashboard-staff",
            number=993003,
            email="dashboard.staff@leeds.ac.uk",
            is_staff=True,
        )
        cls.superuser = Account.objects.create_superuser(
            username="dashboard-admin",
            number=993004,
            email="dashboard.admin@leeds.ac.uk",
            password="test-password",
        )
        tutorial = Tutorial.objects.create(code="DASHBOARD-TUTORIAL", tutor=cls.tutor)
        TutorialAssignment.objects.create(tutorial=tutorial, student=cls.student)

    def context_for(self, visitor):
        """Return the summary context for the student as seen by a visitor."""
        request = RequestFactory().get(f"/accounts/detail/{self.student.number}/")
        request.user = visitor
        view = StudentSummaryView()
        view.request = request
        view.kwargs = {"number": self.student.number}
        return view.get_context_data()

    def test_students_tutor_can_email_student(self):
        """Permit the student's assigned tutor to see the email link."""
        context = self.context_for(self.tutor)

        self.assertTrue(context["can_email_student"])

    def test_superuser_can_email_student(self):
        """Permit a superuser to see the email link."""
        context = self.context_for(self.superuser)

        self.assertTrue(context["can_email_student"])

    def test_unrelated_staff_member_cannot_email_student(self):
        """Hide the email link from staff who are not the student's tutor."""
        context = self.context_for(self.unrelated_staff)

        self.assertFalse(context["can_email_student"])
