"""Admin interface classes for util app."""

# Python imports
import logging

# Django imports
from django.contrib import admin, messages
from django.contrib.flatpages.admin import FlatPageAdmin
from django.contrib.flatpages.models import FlatPage
from django.db import transaction
from django.db.models import F, Prefetch, Q
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone as tz

# external imports
import pandas as pd
from accounts.admin import StudentListFilter
from accounts.models import Cohort, TermDate
from adminsortable2.admin import SortableAdminMixin
from dal_admin_filters import AutocompleteFilter
from import_export.admin import ImportExportModelAdmin
from tinymce.widgets import TinyMCE
from util.admin import add_inlines

# app imports
from .forms import (
    GradebookColumnChangeListForm,
    GradebookColumnForm,
    Test_ScoreForm,
)
from .models import (
    GradebookColumn,
    Module,
    ModuleEnrollment,
    StatusCode,
    Test,
    Test_Attempt,
    Test_Score,
    TestCategory,
)
from .resource import (
    GradebookColumnResource,
    ModuleEnrollmentReource,
    ModuleResource,
    StatusCodeResource,
    Test_AttemptResource,
    Test_ScoreResource,
    TestCategoryResource,
    TestResource,
)
from .tasks import rebuild_one_test

# Register your models here.
logger = logging.getLogger("celery_tasks")


def ModuleListFilter(subfield=None):
    """Construct a module filter on demand."""
    title = f"{subfield.title()} Module" if subfield else "Module"
    parameter = f"{subfield}_module" if subfield else "module"

    class _ModuleListFilter(admin.SimpleListFilter):
        """Filter for selecting modules by their code."""

        def lookups(self, request, model_admin):
            """Lookup Module lists.

            Returns:
                (list of tuples): A list of (code, display_string) tuples for module options.
            """
            return [(mod.code, str(mod)) for mod in Module.objects.all().order_by("code", "exam_code")]

        def queryset(self, request, queryset):
            """Get the module by code."""
            if self.value():
                if self.subfield:
                    query = {f"{self.subfield}__module__code": self.value()}
                else:
                    query = {"module__code": self.value()}
                queryset = queryset.filter(**query)
            return queryset

    _ModuleListFilter.title = title
    _ModuleListFilter.parameter_name = parameter
    _ModuleListFilter.subfield = subfield
    return _ModuleListFilter


class TestCategoryFilter(admin.SimpleListFilter):
    """Filter that uses TestCategories."""

    title = "Category"
    parameter_name = "category_text"

    def lookups(self, request, model_admin):
        """Lookup TestCategory texts."""
        texts = sorted(set([x[0] for x in TestCategory.objects.all().values_list("text")]))
        return [(x, x) for x in texts]

    def queryset(self, request, queryset):
        """Filter on the text field."""
        if self.value() is not None and self.value() != "":
            if queryset.model is GradebookColumn:
                queryset = queryset.filter(category__text=self.value())
            elif queryset.model is Test:
                queryset = queryset.filter(columns__category__text=self.value()).distinct()
            else:
                raise TypeError("Unknown queryset model {queryset.model}")

        return queryset


class ModuleFilter(AutocompleteFilter):
    """Lookup filter for module names."""

    title = "Module"  # filter's title
    field_name = "module"  # field name - ForeignKey to Country model
    autocomplete_url = "minerva:Module_lookup"  # url name of Country autocomplete view


class TestFilter(AutocompleteFilter):
    """Lookup filter for module names."""

    title = "Test"  # filter's title
    field_name = "test"  # field name - ForeignKey to Country model
    autocomplete_url = "minerva:Test_lookup"  # url name of Country autocomplete view
    parameter_name = "test_id"


class Test_ScoreInline(admin.StackedInline):
    """Inline admin for Test Result mapping for VITALS."""

    model = Test_Score
    fields = ["user", "test", "score", "passed"]
    extra = 0
    form = Test_ScoreForm
    show_change_link = True

    def get_queryset(self, request):
        """Load score identities with the inline instead of once per rendered row."""
        return super().get_queryset(request).select_related("user", "test", "test__module")


class AccountTestScoreInline(Test_ScoreInline):
    """Display immutable score identities efficiently on an account page."""

    fk_name = "user"
    readonly_fields = ("user", "test")


class Test_AttemptInline(admin.StackedInline):
    """Inline admin for Test Result mapping for VITALS."""

    model = Test_Attempt
    extra = 0
    show_change_link = True
    fieldsets = (
        (
            "Basic Details",
            {
                "fields": (
                    "test_entry",
                    ("status", "score"),
                    "text",
                    ("created", "attempted", "modified"),
                ),
            },
        ),
    )


class ModuleEnrollmentInline(admin.TabularInline):
    """Inline admin for module enrollments."""

    model = ModuleEnrollment
    extra = 0
    autocomplete_fields = ("student",)
    show_change_link = True

    def get_queryset(self, request):
        """Return an optimised queryset with select_related to avoid N+1 queries."""
        return super().get_queryset(request).select_related("module", "student", "status")


class AccountModuleEnrollmentInline(ModuleEnrollmentInline):
    """Use compact related-object selectors for enrolments on an account page."""

    fk_name = "student"
    autocomplete_fields = ("module", "status")


class TestCategoryInline(admin.StackedInline):
    """Inline admin for module enrollments."""

    model = TestCategory
    extra = 0
    show_change_link = True


add_inlines("accounts.Account", AccountTestScoreInline, "test_results")
add_inlines("accounts.Account", AccountModuleEnrollmentInline, "module_enrollments")


class GradebookColumnInline(admin.StackedInline):
    """Inline Admin for GradebookColumns on Tests."""

    model = GradebookColumn
    extra = 0
    show_change_link = True


@admin.register(Module)
class ModuleAdmin(ImportExportModelAdmin):
    """Admin Class for Module objects."""

    ordering = ("code", "exam_code")
    list_display = ("id", "year", "code", "courseId", "name")
    list_filter = list_display
    search_fields = ["name", "description", "module__year"]
    list_select_related = ("year",)
    autocomplete_fields = ("year", "school", "module_leader", "team_members", "parent_module", "updater")
    inlines = [
        ModuleEnrollmentInline,
    ]
    actions = [
        "generate_marksheet",
        "update_all",
        "update_enrollments",
        "update_columns",
        "update_tests",
        "update_grades",
        "mapping_export",
    ]

    fieldsets = (
        (
            "Basic Details",
            {
                "fields": (
                    ("uuid", "courseId", "parent_module", "year"),
                    ("code", "alt_code", "exam_code"),
                    "name",
                    ("credits", "level", "semester"),
                    "description",
                    ("module_leader", "team_members"),
                    ("updater",),
                ),
                "classes": [
                    "baton-tabs-init",
                    "baton-tab-inline-student_enrollments",
                ],
            },
        ),
    )

    @admin.action(description="Generate Marksheet")
    def generate_marksheet(self, request, queryset):
        """Call the makrsheet generation method for the selected module."""
        if queryset.count() == 1:
            return queryset.first().generate_marksheet()
        self.message_user(
            request,
            "Can only generate a marksheet for a single module at this tyime",
            level=messages.ERROR,
            extra_tags="",
            fail_silently=False,
        )
        queryset.update(status="p")

    @admin.action(description="Update the categories for module")
    def update_categries(self, request, queryset):
        """Update test categories for selected modules from JSON data.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected modules.
        """
        count = queryset.count()
        for module in queryset.all():
            module.update_from_json(categories=True, grades=False)
        self.message_user(request, f"Updated categories for {count} module(s).", messages.SUCCESS)

    @admin.action(description="Update the Grades for module")
    def update_grades(self, request, queryset):
        """Update grades for selected modules from JSON data.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected modules.
        """
        count = queryset.count()
        for module in queryset.all():
            module.update_from_json(grades=True)
        self.message_user(request, f"Updated grades for {count} module(s).", messages.SUCCESS)

    @admin.action(description="Update the enrollments for module")
    def update_enrollments(self, request, queryset):
        """Update enrollments for selected modules from JSON data.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected modules.
        """
        count = queryset.count()
        for module in queryset.all():
            module.update_from_json(enrollments=True, grades=False)
        self.message_user(request, f"Updated enrollments for {count} module(s).", messages.SUCCESS)

    @admin.action(description="Update Tests for module")
    def update_tests(self, request, queryset):
        """Update tests for selected modules from JSON data.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected modules.
        """
        count = queryset.count()
        for module in queryset.all():
            module.update_from_json(tests=True, grades=False)
        self.message_user(request, f"Updated tests for {count} module(s).", messages.SUCCESS)

    @admin.action(description="Update Gradescope Columns for module")
    def update_columns(self, request, queryset):
        """Call the GradescopoeColumns generation from json method for the selected module."""
        count = queryset.count()
        for module in queryset.all():
            module.update_from_json(columns=True, grades=False)
        self.message_user(request, f"Updated Gradescope columns for {count} module(s).", messages.SUCCESS)

    @admin.action(description="Full update of categories, columns, tests and grades for Module")
    def update_all(self, request, queryset):
        """Perform full update of all module data from JSON.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected modules.
        """
        count = queryset.count()
        done = []
        for module in queryset.all():
            import_one_module.delay(module.pk)
            done.append(str(module))
        self.message_user(request, f"Requested full update for {','.join(done)}.", messages.SUCCESS)
        self.message_user(
            request, "Once jobs have run, run the Update All Users Task to rebuild VITALs", messages.SUCCESS
        )

    @admin.action(description="Generate Tests-VITAL mapping for module")
    def mapping_export(self, request, queryset):
        """Make an excel file showing the tests-VITALs mappings."""
        if queryset.count() != 1:
            self.message_user(request, "Select only one module at a time for this function")
            return
        module = queryset.first()
        tests = module.tests.all().order_by("release_date")
        vitals = module.VITALS.model.objects.filter(module__in=Module.objects.filter(VITALS__tests__module=module))
        data = []
        for v in vitals.all():
            row = {"VITAL": f"{v.VITAL_ID}\n{v.name}"}
            row.update({"t.name": "" for t in tests.all()})
            for vm in v.tests_mappings.all():
                row[vm.test.name] = "X"
            data.append(row)
        df = pd.DataFrame(data).set_index("VITAL")
        response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f"attachment; filename=VITALs_map_{module.code}.xlsx"

        df.to_excel(response)
        return response

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return ModuleResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return ModuleResource


@admin.register(Test)
class TestAdmin(ImportExportModelAdmin):
    """Admin Class for Test objects."""

    list_display = (
        "test_id",
        "module",
        "name",
        "category",
        "score_possible",
        "passing_score",
        "grading_due",
        "release_date",
        "recommended_date",
        "locked",
    )
    list_editable = [
        "score_possible",
        "passing_score",
        "grading_due",
        "release_date",
        "recommended_date",
        "locked",
    ]
    list_filter = (ModuleListFilter(), TestCategoryFilter, "grading_due", "release_date", "recommended_date", "locked")
    search_fields = ["name", "module__name", "module__year__name", "category__text"]
    list_select_related = ("module", "category")
    inlines = [
        GradebookColumnInline,
        Test_ScoreInline,
    ]
    fieldsets = (
        (
            "Basic Details",
            {
                "fields": (
                    (
                        "test_id",
                        "module",
                    ),
                    (
                        "category",
                        "name",
                        "locked",
                    ),
                    "description",
                    ("score_possible", "passing_score", "suppress_numerical_score"),
                    ("grading_attemptsAllowed", "ignore_zero", "ignore_waiting"),
                ),
                "classes": [
                    "baton-tabs-init",
                    "baton-tab-fs-dates",
                    "baton-tab-inline-results",
                ],
            },
        ),
        (
            "Dates",
            {
                "fields": ("grading_due", "release_date", "recommended_date"),
                "classes": ("tab-fs-dates",),
            },
        ),
    )
    actions = ["update_dates", "clear_test_results", "update_test_results"]

    @admin.action(description="Update dates for current cohort.")
    def update_dates(self, request, queryset):
        """Increment all test dates for the current year."""
        updated = 0
        for obj in queryset.all():
            try:
                obj.release_date = TermDate.next_year(obj.release_date, Cohort.current).datetime
                obj.recommended_date = TermDate.next_year(obj.recommended_date, cohort=Cohort.current).datetime
                obj.grading_due = TermDate.next_year(obj.grading_due, cohort=Cohort.current).datetime
                obj.save()
                updated += 1
            except ValueError:
                pass
        self.message_user(request, f"Updated dates for {updated} test(s).", messages.SUCCESS)

    @admin.action(description="Update test results from json.")
    def update_test_results(self, request, queryset):
        """Update the test results for this tests.

        Notes:
            This should then be followed with a call to update the users records to award VITALs etc.
        """

        tests_qs = queryset.prefetch_related(
            Prefetch(
                "columns",
                queryset=GradebookColumn.objects.order_by("priority"),
                to_attr="_ordered_columns",
            )
        )
        for test in tests_qs:
            rebuild_one_test.delay(test.pk)
            self.message_user(request, f"Update test results for {test.name} requested", messages.SUCCESS)
        self.message_user(request, "Run update all users background task to update VITALs now", messages.SUCCESS)

    @admin.action(description="Clear test results.")
    def clear_test_results(self, request, queryset):
        """Delete all the test results for this tests.

        Notes:
            In general this will not be a permanent effect as the next update will likely regenerate test results.
        """
        count = queryset.count()
        for obj in queryset.all():
            obj.results.all().delete()
        self.message_user(request, f"Cleared test results for {count} test(s).", messages.SUCCESS)

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return TestResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return TestResource


@admin.register(TestCategory)
class TestCategoryAdmin(SortableAdminMixin, ImportExportModelAdmin):
    """Admin Interface for TestCategory."""

    list_display = ["module", "text", "in_dashboard", "dashboard_plot", "label", "search", "weighting"]
    list_display_links = ["text"]
    list_filter = [ModuleListFilter(), "text", "in_dashboard", "dashboard_plot"]
    search_fields = ["module__name", "module__code", "text", "label"]
    list_editable = ["in_dashboard", "dashboard_plot", "label", "weighting"]
    list_select_related = ("module",)
    readonly_fields = ["module", "text", "category_id"]

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return TestCategoryResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return TestCategoryResource


@admin.register(GradebookColumn)
class GradebookColumnAdmin(ImportExportModelAdmin):
    """Admin class for Gradebook columns."""

    form = GradebookColumnForm

    list_display = ("gradebook_id", "name", "module", "test", "category", "priority")
    list_filter = ["test", ModuleListFilter(), TestCategoryFilter]
    search_fields = [
        "gradebook_id",
        "name",
        "test__name",
        "test__test_id",
        "module__code",
        "module__name",
        "category__text",
    ]
    list_editable = ["test", "priority"]
    list_select_related = ("module", "test", "category")

    def get_changelist_form(self, request, **kwargs):
        """Return a form for the changelist with module-filtered Test choices.

        Args:
            request (HttpRequest):
                The current HTTP request.

        Keyword Parameters:
            **kwargs: Additional keyword arguments (unused).

        Returns:
            (GradebookColumnChangeListForm):
                The form class that limits the ``test`` dropdown to tests belonging
                to the same module as each row's :class:`GradebookColumn` instance.
        """
        return GradebookColumnChangeListForm

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return GradebookColumnResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return GradebookColumnResource


@admin.register(Test_Score)
class Test_ScoreAdmin(ImportExportModelAdmin):
    """Admin Class for Module objects."""

    list_display = (
        "user",
        "test",
        "status",
        "score",
        "passed",
    )
    list_filter = (
        "user",
        TestFilter,
        "status",
        "score",
        "passed",
    )
    search_fields = ["user__last_name", "user__username", "test__name", "test__module__name"]
    list_select_related = ("user", "test", "test__module")
    inlines = [
        Test_AttemptInline,
    ]
    form = Test_ScoreForm
    fieldsets = (
        (
            "Basic Details",
            {
                "fields": (
                    ("user", "test"),
                    ("status", "score", "passed"),
                    "text",
                ),
                "classes": [
                    "baton-tabs-init",
                    "baton-tab-inline-attempts",
                ],
            },
        ),
    )

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return Test_ScoreResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return Test_ScoreResource


@admin.register(Test_Attempt)
class Test_AtemptAdmin(ImportExportModelAdmin):
    """Admin Class for Module objects."""

    list_display = (
        "attempt_id",
        "test_entry",
        "status",
        "score",
        "created",
        "attempted",
        "modified",
    )
    list_filter = list_display
    search_fields = [
        "test_entry__user__last_name",
        "test_entry__user__username",
        "test_entry__test__name",
        "test_entry__test__module__name",
    ]
    list_select_related = ("test_entry", "test_entry__user", "test_entry__test", "test_entry__test__module")

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return Test_AttemptResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return Test_AttemptResource


@admin.register(StatusCode)
class StatusCodeAdmin(ImportExportModelAdmin):
    """Admin Class for Status Code Resources."""

    list_display = ["code", "explanation", "capped", "valid", "resit", "level"]
    list_filter = list_display
    search_fields = list_filter[:2] + ["level"]

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return StatusCodeResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return StatusCodeResource


@admin.register(ModuleEnrollment)
class ModuleEnrollmentAdmin(ImportExportModelAdmin):
    """Admin interface for ModuleEnrollment objects."""

    actions = ("pass_all_vitals",)
    list_display = ("module", "student", "status", "locked")
    list_editable = ("status", "locked")
    list_filter = (ModuleListFilter(), StudentListFilter, "status", "locked")
    search_fields = [
        "module__name",
        "module__code",
        "student__last_name",
        "student__first_name",
        "student__number",
        "student__username",
        "status__code",
        "status__explanation",
    ]
    list_select_related = ("module", "student", "status")

    @admin.action(description="Pass and lock all VITALs for selected enrolments")
    def pass_all_vitals(self, request, queryset):
        """Pass and lock every VITAL belonging to each selected enrolment's module.

        Args:
            request: The HTTP request object.
            queryset: The selected module enrolments.
        """
        now = tz.now()
        result_count = 0
        enrolments = queryset.select_related("student", "module").prefetch_related("module__VITALS")

        with transaction.atomic():
            for enrolment in enrolments:
                result_count += enrolment.pass_all_vitals(locked_by=request.user, date_passed=now)

        self.message_user(
            request,
            f"Passed and locked {result_count} VITAL result(s) for {len(enrolments)} module enrolment(s).",
            messages.SUCCESS,
        )

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return ModuleEnrollmentReource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return ModuleEnrollmentReource


admin.site.unregister(FlatPage)


@admin.register(FlatPage)
class TinyMCEFlatPageAdmin(FlatPageAdmin):
    """Admin for Flatpages that uses TinyMCE for the content."""

    list_display = ["url", "title", "enable_comments"]
    list_filters = ["url", "title", "enable_comments"]
    suit_list_filter_horizontal = ["url", "title", "enable_comments"]

    def formfield_for_dbfield(self, db_field, **kwargs):  #  pylint: disable=arguments-differ
        """Create the form fields for the content text area."""
        if db_field.name == "content":
            ret = db_field.formfield(
                widget=TinyMCE(
                    attrs={"cols": 80, "rows": 30},
                    mce_attrs={"external_link_list_url": reverse("tinymce-linklist")},
                )
            )
            return ret
        return super().formfield_for_dbfield(db_field, **kwargs)
