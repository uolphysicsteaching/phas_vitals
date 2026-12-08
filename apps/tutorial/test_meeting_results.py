"""Tests for the staff-facing meeting attendance matrix."""

# Django imports
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import include, path, reverse

# external imports
from accounts.models import Account, Cohort, Programme
from minerva.models import Module, ModuleEnrollment, StatusCode

# app imports
from .forms import MeetingModuleSelectForm
from .models import Meeting, MeetingAttendance, Tutorial, TutorialAssignment


def empty_view(request):
    """Provide a minimal target required by the shared base template."""
    del request
    return HttpResponse()


urlpatterns = [
    path("accounts/", include("accounts.urls")),
    path("tutorial/", include("tutorial.urls")),
    path("logout/", empty_view, name="core_logout"),
]


@override_settings(ROOT_URLCONF=__name__)
class MeetingAttendanceResultsTests(TestCase):
    """Verify module filtering, attendance display, and role-based student scope."""

    @classmethod
    def setUpTestData(cls):
        """Create two tutors and students enrolled across two modules."""
        cls.cohort = Cohort.objects.create(name="209901")
        cls.programme = Programme.objects.create(code="PHY", name="Physics")
        cls.status = StatusCode.objects.create(code="RE")
        cls.tutor = Account.objects.create_user(
            username="results-tutor",
            number=992001,
            password="test",
            is_staff=True,
        )
        cls.other_tutor = Account.objects.create_user(
            username="results-other-tutor",
            number=992002,
            password="test",
            is_staff=True,
        )
        cls.superuser = Account.objects.create_superuser(
            username="results-admin",
            number=992003,
            password="test",
        )
        cls.module = Module.objects.create(
            uuid="meeting-results-module",
            code="PHAS1900",
            name="Meeting results",
            year=cls.cohort,
        )
        cls.empty_module = Module.objects.create(
            uuid="meeting-results-empty",
            code="PHAS1901",
            name="No meetings",
            year=cls.cohort,
        )
        meeting_schedule = (
            ("Third meeting", 2, 1),
            ("Second meeting", 1, 2),
            ("First meeting", 1, 1),
            ("Fourth meeting", 2, 2),
        )
        cls.meetings = [
            Meeting.objects.create(
                name=name,
                module=cls.module,
                due_semester=semester,
                due_week=week,
            )
            for name, semester, week in meeting_schedule
        ]
        cls.ordered_meetings = sorted(cls.meetings, key=lambda meeting: (meeting.due_semester, meeting.due_week))
        cls.students = []
        statuses = list(MeetingAttendance.Status.values)
        for index, attendance_status in enumerate(statuses, 1):
            student = Account.objects.create_user(
                username=f"results-student-{index}",
                number=992100 + index,
                password="test",
                first_name=f"Student {index}",
                last_name="Visible",
                programme=cls.programme,
            )
            tutorial = Tutorial.objects.create(code=f"RESULTS-{index}", tutor=cls.tutor, cohort=cls.cohort)
            TutorialAssignment.objects.create(tutorial=tutorial, student=student)
            ModuleEnrollment.objects.create(module=cls.module, student=student, status=cls.status)
            MeetingAttendance.objects.create(
                meeting=cls.meetings[index - 1],
                student=student,
                staff=cls.tutor,
                status=attendance_status,
                flag=attendance_status == MeetingAttendance.Status.NO_SHOW,
            )
            cls.students.append(student)

        cls.other_student = Account.objects.create_user(
            username="results-other-student",
            number=992200,
            password="test",
            first_name="Other tutor",
            last_name="Student",
            programme=cls.programme,
        )
        other_tutorial = Tutorial.objects.create(code="RESULTS-OTHER", tutor=cls.other_tutor, cohort=cls.cohort)
        TutorialAssignment.objects.create(tutorial=other_tutorial, student=cls.other_student)
        ModuleEnrollment.objects.create(module=cls.module, student=cls.other_student, status=cls.status)

    def post_results(self, user, query="", **extra):
        """Log in as ``user`` and select the meeting module."""
        self.client.force_login(user)
        return self.client.post(
            reverse("tutorial:meeting-attendance-results") + query,
            {"module": self.module.pk},
            **extra,
        )

    def test_module_selector_only_lists_modules_with_meetings(self):
        """Exclude modules which have no meeting templates."""
        choices = MeetingModuleSelectForm().fields["module"].queryset

        self.assertIn(self.module, choices)
        self.assertNotIn(self.empty_module, choices)

    def test_superuser_sees_all_enrolled_students_and_status_glyphs(self):
        """Render every enrolled student and the three visible attendance outcomes."""
        response = self.post_results(self.superuser)

        self.assertEqual(response.status_code, 200)
        for student in (*self.students, self.other_student):
            self.assertContains(response, student.display_name)
            self.assertContains(response, student.number)
        for label in ("Attended in person", "Attended online", "Arranged but no show"):
            self.assertContains(response, label)
        for colour in ("attendance-in-person", "attendance-online", "attendance-no-show"):
            self.assertContains(response, colour)
        for student, meeting in zip(self.students[:3], self.meetings[:3]):
            record = MeetingAttendance.objects.get(student=student, meeting=meeting)
            self.assertContains(
                response,
                reverse("tutorial:meeting-attendance-detail", kwargs={"pk": record.pk}),
            )
        no_contact = MeetingAttendance.objects.get(student=self.students[3], meeting=self.meetings[3])
        self.assertNotContains(
            response,
            reverse("tutorial:meeting-attendance-detail", kwargs={"pk": no_contact.pk}),
        )
        self.assertContains(response, "bi-flag-fill")
        self.assertContains(response, "Arranged but no show; Flagged")
        self.assertContains(response, "Physics")

    def test_table_has_requested_columns_in_meeting_schedule_order(self):
        """Show identity columns followed by meetings ordered by semester and week."""
        response = self.post_results(self.superuser)
        table = response.context["attendance_results"]

        self.assertEqual(
            list(table.columns.names()),
            ["student", "number", "programme", "tutor", *(meeting.name for meeting in self.ordered_meetings)],
        )

    def test_tutor_only_sees_their_own_tutees(self):
        """Limit an ordinary staff member to students currently assigned to them."""
        response = self.post_results(self.tutor)

        self.assertEqual(response.status_code, 200)
        for student in self.students:
            self.assertContains(response, student.display_name)
        self.assertNotContains(response, self.other_student.display_name)

    def test_other_tutor_only_sees_their_tutee(self):
        """Apply the tutor restriction using the requesting staff account."""
        response = self.post_results(self.other_tutor)

        self.assertContains(response, self.other_student.display_name)
        for student in self.students:
            self.assertNotContains(response, student.display_name)

    def test_non_staff_cannot_view_the_matrix(self):
        """Do not expose the attendance matrix to a student account."""
        response = self.post_results(self.students[0])

        self.assertNotEqual(response.status_code, 200)

    def test_next_batch_uses_the_htmx_partial(self):
        """Return table rows rather than the full page for HTMX pagination."""
        for index in range(7):
            student = Account.objects.create_user(
                username=f"results-paged-{index}",
                number=992300 + index,
                password="test",
                first_name=f"Paged {index}",
                last_name="Student",
                programme=self.programme,
            )
            tutorial = Tutorial.objects.create(code=f"RESULTS-PAGED-{index}", tutor=self.tutor, cohort=self.cohort)
            TutorialAssignment.objects.create(tutorial=tutorial, student=student)
            ModuleEnrollment.objects.create(module=self.module, student=student, status=self.status)

        response = self.post_results(
            self.superuser,
            query="?page=2",
            HTTP_HX_REQUEST="true",
            HTTP_HX_TRIGGER="next_batch",
        )

        self.assertTemplateUsed(response, "tutorial/parts/meeting_attendance_results_next_batch.html")
        self.assertNotContains(response, "<h2>Meeting attendance</h2>", html=True)
        self.assertEqual(response.context["attendance_results"].page.number, 2)
        self.assertEqual(len(response.context["attendance_results"].page.object_list), 2)
