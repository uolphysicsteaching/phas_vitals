"""Regression tests for staff academic-workflow access scopes."""

# Django imports
from django.test import RequestFactory, TestCase

# external imports
from accounts.models import Account, Cohort
from tutorial.models import Tutorial, TutorialAssignment

# app imports
from . import views
from .access import scoped_modules_for_user, scoped_students_for_user
from .forms import (
    ModuleSelectForm,
    ModuleSelectPlotForm,
    TestImportForm as ImportForm,
)
from .models import Module, ModuleEnrollment, StatusCode, Test as GradebookTest
from .views import (
    CompleteModuleMarksheetView,
    GenerateModuleMarksheetView,
    ModuleAutocomplete,
    TestDetailView as DetailView,
)


class StaffAcademicAccessTests(TestCase):
    """Test the staff access policy used by marksheet workflows."""

    @classmethod
    def setUpTestData(cls):
        """Create staff, tutor, module, and enrolment relationships."""
        cls.cohort = Cohort.objects.create(name="202829")
        cls.status = StatusCode.objects.create(code="RE")
        cls.module_staff = Account.objects.create_user(username="module-staff", number=882001, is_staff=True)
        cls.tutor = Account.objects.create_user(username="tutor-staff", number=882002, is_staff=True)
        cls.unrelated_staff = Account.objects.create_user(username="unrelated-staff", number=882003, is_staff=True)
        cls.superuser = Account.objects.create_superuser(username="access-admin", number=882004, password="test")
        cls.role_student = Account.objects.create_user(username="role-student", number=882005)
        cls.tutee = Account.objects.create_user(username="tutee", number=882006)
        cls.tutee_module_peer = Account.objects.create_user(username="tutee-peer", number=882007)
        cls.unrelated_student = Account.objects.create_user(username="unrelated-student", number=882008)

        cls.role_module = Module.objects.create(
            uuid="role-module", code="PHAS1000", name="Role module", year=cls.cohort, module_leader=cls.module_staff
        )
        cls.tutee_module = Module.objects.create(
            uuid="tutee-module", code="PHAS2000", name="Tutee module", year=cls.cohort
        )
        cls.unrelated_module = Module.objects.create(
            uuid="unrelated-module", code="PHAS3000", name="Unrelated module", year=cls.cohort
        )
        for module, student, test_id in (
            (cls.role_module, cls.role_student, "role-test"),
            (cls.tutee_module, cls.tutee, "tutee-test"),
            (cls.unrelated_module, cls.unrelated_student, "unrelated-test"),
        ):
            ModuleEnrollment.objects.create(module=module, student=student, status=cls.status)
            GradebookTest.objects.create(module=module, test_id=test_id, name=test_id)
        ModuleEnrollment.objects.create(module=cls.tutee_module, student=cls.tutee_module_peer, status=cls.status)
        tutorial = Tutorial.objects.create(code="ACCESS-TUTORIAL", tutor=cls.tutor, cohort=cls.cohort)
        TutorialAssignment.objects.create(tutorial=tutorial, student=cls.tutee)

    def test_scope_matches_staff_roles_and_tutees(self):
        """Allow role modules and tutee modules without exposing unrelated records."""
        self.assertSetEqual(
            set(scoped_modules_for_user(self.module_staff)),
            {self.role_module},
        )
        self.assertSetEqual(
            set(scoped_students_for_user(self.module_staff)),
            {self.role_student},
        )
        self.assertSetEqual(
            set(scoped_modules_for_user(self.tutor)),
            {self.tutee_module},
        )
        self.assertSetEqual(set(scoped_students_for_user(self.tutor)), {self.tutee})
        self.assertSetEqual(
            set(scoped_modules_for_user(self.superuser)),
            {self.role_module, self.tutee_module, self.unrelated_module},
        )

    def test_marksheet_forms_reject_unrelated_module_ids(self):
        """Reject direct module IDs that are not in the staff member's scope."""
        for form_class in (ModuleSelectForm, ImportForm):
            form = form_class(data={"module": self.unrelated_module.pk}, user=self.module_staff)
            self.assertFalse(form.is_valid())
            self.assertIn("module", form.errors)

    def test_marksheet_views_bind_forms_to_requesting_staff_scope(self):
        """Pass the requester into both staff marksheet forms before validation."""
        request_factory = RequestFactory()
        for view_class in (GenerateModuleMarksheetView, CompleteModuleMarksheetView):
            request = request_factory.post("/", data={"module": self.unrelated_module.pk})
            request.user = self.module_staff
            view = view_class()
            view.setup(request)
            form = view.get_form()
            self.assertFalse(form.is_valid())
            self.assertIn("module", form.errors)

    def test_tutor_and_superuser_keep_expected_marksheet_choices(self):
        """Retain tutee-derived access for tutors and global access for superusers."""
        tutor_choices = set(ModuleSelectForm(user=self.tutor).fields["module"].queryset)
        superuser_choices = set(ModuleSelectForm(user=self.superuser).fields["module"].queryset)
        self.assertEqual(tutor_choices, {self.tutee_module})
        self.assertSetEqual(superuser_choices, {self.role_module, self.tutee_module, self.unrelated_module})

    def test_module_plot_form_rejects_unrelated_module_ids(self):
        """Apply the shared module scope to aggregate results charts."""
        form = ModuleSelectPlotForm(data={"module": self.unrelated_module.pk}, user=self.module_staff)

        self.assertFalse(form.is_valid())
        self.assertIn("module", form.errors)

    def test_test_detail_and_autocomplete_are_scoped_for_staff(self):
        """Do not expose foreign tests or modules through supporting staff endpoints."""
        request_factory = RequestFactory()
        request = request_factory.get("/")
        request.user = self.module_staff

        detail_view = DetailView()
        detail_view.request = request
        self.assertSetEqual(
            set(detail_view.get_queryset()),
            {GradebookTest.objects.get(module=self.role_module)},
        )

        module_lookup = ModuleAutocomplete()
        module_lookup.request = request
        module_lookup.q = ""
        self.assertSetEqual(set(module_lookup.get_queryset()), {self.role_module})

        test_lookup = views.TestAutocomplete()
        test_lookup.request = request
        test_lookup.q = ""
        self.assertSetEqual(
            set(test_lookup.get_queryset()),
            {GradebookTest.objects.get(module=self.role_module)},
        )
