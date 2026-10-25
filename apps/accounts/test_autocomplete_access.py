"""Regression tests for scoped account, module, and test autocompletes."""

# Django imports
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase

# external imports
from minerva.models import (
    Module,
    ModuleEnrollment,
    StatusCode,
    Test as GradebookTest,
)
from tutorial.models import Tutorial, TutorialAssignment

# app imports
from . import lookups, views
from .models import Account, Cohort, School


class AutocompleteAccessTests(TestCase):
    """Test account-directory and academic autocomplete visibility."""

    @classmethod
    def setUpTestData(cls):
        """Create related and unrelated directory records."""
        cls.cohort = Cohort.objects.create(name="202829")
        cls.status = StatusCode.objects.create(code="RE")
        cls.student_group = Group.objects.create(name="Student")

        cls.student = cls._student("student", 992001)
        cls.peer = cls._student("peer", 992002)
        cls.role_student = cls._student("role-student", 992003)
        cls.tutee = cls._student("tutee", 992004)
        cls.unrelated_student = cls._student("unrelated-student", 992005)

        cls.tutor = cls._staff("tutor", 992101)
        cls.module_leader = cls._staff("module-leader", 992102)
        cls.team_member = cls._staff("team-member", 992103)
        cls.school_manager = cls._staff("school-manager", 992104)
        cls.unrelated_staff = cls._staff("unrelated-staff", 992105)
        cls.superuser = Account.objects.create_superuser(username="autocomplete-admin", number=992106, password="test")

        school = School.objects.create(name="Scoped School", code="SCOP")
        school.managers.add(cls.school_manager)
        cls.enrolled_module = Module.objects.create(
            uuid="enrolled-module",
            code="PHAS1000",
            name="Enrolled module",
            year=cls.cohort,
            school=school,
            module_leader=cls.module_leader,
        )
        cls.enrolled_module.team_members.add(cls.team_member)
        cls.role_module = Module.objects.create(
            uuid="role-module",
            code="PHAS2000",
            name="Role module",
            year=cls.cohort,
            module_leader=cls.module_leader,
        )
        cls.tutee_module = Module.objects.create(
            uuid="tutee-module", code="PHAS3000", name="Tutee module", year=cls.cohort
        )
        cls.peer_module = Module.objects.create(
            uuid="peer-module",
            code="PHAS3500",
            name="Peer's unrelated module",
            year=cls.cohort,
            module_leader=cls.unrelated_staff,
        )
        cls.unrelated_module = Module.objects.create(
            uuid="unrelated-module",
            code="PHAS4000",
            name="Unrelated module",
            year=cls.cohort,
            module_leader=cls.unrelated_staff,
        )
        for module, student in (
            (cls.enrolled_module, cls.student),
            (cls.enrolled_module, cls.peer),
            (cls.peer_module, cls.peer),
            (cls.role_module, cls.role_student),
            (cls.tutee_module, cls.tutee),
            (cls.unrelated_module, cls.unrelated_student),
        ):
            ModuleEnrollment.objects.create(module=module, student=student, status=cls.status)

        cls.enrolled_test = GradebookTest.objects.create(
            module=cls.enrolled_module, test_id="enrolled-test", name="Enrolled test"
        )
        cls.role_test = GradebookTest.objects.create(module=cls.role_module, test_id="role-test", name="Role test")
        cls.tutee_test = GradebookTest.objects.create(module=cls.tutee_module, test_id="tutee-test", name="Tutee test")
        cls.peer_test = GradebookTest.objects.create(module=cls.peer_module, test_id="peer-test", name="Peer test")
        cls.unrelated_test = GradebookTest.objects.create(
            module=cls.unrelated_module, test_id="unrelated-test", name="Unrelated test"
        )

        tutorial = Tutorial.objects.create(code="AUTOCOMPLETE-TUTORIAL", tutor=cls.tutor, cohort=cls.cohort)
        TutorialAssignment.objects.create(tutorial=tutorial, student=cls.student)
        TutorialAssignment.objects.create(tutorial=tutorial, student=cls.tutee)

    @classmethod
    def _student(cls, username, number):
        """Create an active student recognised by legacy ajax-select filters."""
        student = Account.objects.create_user(username=username, number=number)
        student.groups.add(cls.student_group)
        return student

    @staticmethod
    def _staff(username, number):
        """Create a staff account."""
        return Account.objects.create_user(username=username, number=number, is_staff=True)

    @staticmethod
    def _request(user):
        """Create a request with the supplied authenticated principal."""
        request = RequestFactory().get("/")
        request.user = user
        return request

    def _dal_queryset(self, view_class, user, query=""):
        """Run a DAL queryset view directly with its request context."""
        view = view_class()
        view.request = self._request(user)
        view.q = query
        return view.get_queryset()

    def test_students_can_only_discover_themselves_and_related_academic_contacts(self):
        """Block a student from enumerating peers, unrelated staff, and academic records."""
        self.assertSetEqual(
            set(self._dal_queryset(views.StudentAutocomplete, self.student)),
            {self.student},
        )
        self.assertSetEqual(
            set(self._dal_queryset(views.StudentAutocomplete, self.student, "unrelated")),
            set(),
        )
        self.assertSetEqual(
            set(lookups.StudentAccountLookup().get_query("", self._request(self.student))),
            {self.student},
        )

        related_staff = {self.tutor, self.module_leader, self.team_member, self.school_manager}
        self.assertSetEqual(set(self._dal_queryset(views.StaffAutocomplete, self.student)), related_staff)
        self.assertSetEqual(
            set(lookups.AcademicAccountLookup().get_query("", self._request(self.student))), related_staff
        )
        self.assertSetEqual(
            set(lookups.TutorAccountLookup().get_query("", self._request(self.student))), related_staff
        )
        self.assertSetEqual(
            set(self._dal_queryset(views.StaffAutocomplete, self.student, "unrelated")),
            set(),
        )

        # external imports
        from minerva import views as minerva_views

        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.ModuleAutocomplete, self.student)),
            {self.enrolled_module},
        )
        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.TestAutocomplete, self.student)),
            {self.enrolled_test},
        )

    def test_staff_can_discover_only_their_role_and_tutee_scope(self):
        """Retain authorised staff lookup results without exposing unrelated records."""
        self.assertSetEqual(
            set(self._dal_queryset(views.StudentAutocomplete, self.module_leader)),
            {self.student, self.peer, self.role_student},
        )
        self.assertSetEqual(
            set(lookups.StudentAccountLookup().get_query("", self._request(self.module_leader))),
            {self.student, self.peer, self.role_student},
        )
        self.assertSetEqual(
            set(self._dal_queryset(views.StaffAutocomplete, self.module_leader)),
            {self.tutor, self.module_leader, self.team_member, self.school_manager},
        )
        self.assertSetEqual(
            set(lookups.AcademicAccountLookup().get_query("", self._request(self.module_leader))),
            {self.tutor, self.module_leader, self.team_member, self.school_manager},
        )
        self.assertSetEqual(
            set(self._dal_queryset(views.StaffAutocomplete, self.module_leader, "unrelated")),
            set(),
        )

        # external imports
        from minerva import views as minerva_views

        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.ModuleAutocomplete, self.module_leader)),
            {self.enrolled_module, self.role_module},
        )
        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.TestAutocomplete, self.module_leader)),
            {self.enrolled_test, self.role_test},
        )

        self.assertSetEqual(
            set(self._dal_queryset(views.StudentAutocomplete, self.tutor)),
            {self.student, self.tutee},
        )
        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.ModuleAutocomplete, self.tutor)),
            {self.enrolled_module, self.tutee_module},
        )
        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.TestAutocomplete, self.tutor)),
            {self.enrolled_test, self.tutee_test},
        )

    def test_superusers_remain_unrestricted_and_anonymous_requests_are_empty(self):
        """Preserve superuser access and deny anonymous autocomplete discovery."""
        self.assertSetEqual(
            set(self._dal_queryset(views.StudentAutocomplete, self.superuser)),
            {self.student, self.peer, self.role_student, self.tutee, self.unrelated_student},
        )
        self.assertSetEqual(
            set(self._dal_queryset(views.StaffAutocomplete, self.superuser)),
            {
                self.tutor,
                self.module_leader,
                self.team_member,
                self.school_manager,
                self.unrelated_staff,
                self.superuser,
            },
        )

        # external imports
        from minerva import views as minerva_views

        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.ModuleAutocomplete, self.superuser)),
            {self.enrolled_module, self.role_module, self.tutee_module, self.peer_module, self.unrelated_module},
        )
        self.assertSetEqual(
            set(self._dal_queryset(minerva_views.TestAutocomplete, self.superuser)),
            {self.enrolled_test, self.role_test, self.tutee_test, self.peer_test, self.unrelated_test},
        )
        self.assertSetEqual(
            set(lookups.StudentAccountLookup().get_query("", self._request(self.superuser))),
            {self.student, self.peer, self.role_student, self.tutee, self.unrelated_student},
        )
        self.assertSetEqual(
            set(lookups.AcademicAccountLookup().get_query("", self._request(self.superuser))),
            {
                self.tutor,
                self.module_leader,
                self.team_member,
                self.school_manager,
                self.unrelated_staff,
                self.superuser,
            },
        )

        anonymous = AnonymousUser()
        self.assertFalse(self._dal_queryset(views.StudentAutocomplete, anonymous).exists())
        self.assertFalse(self._dal_queryset(views.StaffAutocomplete, anonymous).exists())
        self.assertFalse(self._dal_queryset(minerva_views.ModuleAutocomplete, anonymous).exists())
        self.assertFalse(self._dal_queryset(minerva_views.TestAutocomplete, anonymous).exists())
        with self.assertRaises(PermissionDenied):
            lookups.StudentAccountLookup().check_auth(self._request(anonymous))
