"""Admin interfaces classes for the accounts app."""

# Python imports
import csv
from io import StringIO

# Django imports
from django.apps import apps
from django.contrib import messages
from django.contrib.admin import (
    ModelAdmin,
    RelatedOnlyFieldListFilter,
    SimpleListFilter,
    action,
    register,
    site,
    sites,
)
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.db.models import Case, Count, F, Value, When
from django.http import StreamingHttpResponse
from django.utils.translation import gettext_lazy as _

# external imports
from import_export.admin import ImportExportMixin, ImportExportModelAdmin

# app imports
from .forms import UserAdminForm
from .models import (
    Account,
    AccountGroup,
    Cohort,
    ImpersonationLog,
    Programme,
    School,
    Section,
    TermDate,
    Year,
)
from .resource import (
    CohortResource,
    GroupResource,
    ProgrammeResource,
    SchoolResource,
    SectionResource,
    TermDateResource,
    UserResource,
    YearResource,
)
from .tasks import update_all_users, update_specified_users


class StudentListFilter(SimpleListFilter):
    """A filter for selecting student accounts sorted by surname."""

    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Student"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "student"

    def lookups(self, request, model_admin):
        """Return a sorted list of student names.

        Returns:
            (tuple): A tuple of (username, display_name) tuples for student options.
        """
        students = (
            Account.students.filter(groups__name="Student")
            .order_by("year", "last_name", "first_name")
            .values_list("username", "first_name", "last_name")
        )
        return tuple([(username, f"{last} {first}") for username, first, last in students])

    def queryset(self, request, queryset):
        """Return the object with a student of the right username."""
        # Compare the requested value (either '80s' or '90s')
        # to decide how to filter the queryset.
        fields = [f.name for f in queryset.model._meta.get_fields()]
        if self.value() is None:
            return queryset
        if "user" in fields:
            return queryset.filter(user__username=self.value())
        elif "student" in fields:
            return queryset.filter(student__username=self.value())


class TutorialListFilter(SimpleListFilter):
    """Filter accounts by tutorial group."""

    title = "Tutorial Group"
    parameter_name = "tutorial"

    def lookups(self, request, model_admin):
        """Get a list of tutorial groups."""
        Tutorial = apps.get_model("tutorial", "tutorial")
        ret = [("Not Assigned", "Not assigned")]
        ret.extend([(x.pk, x.code) for x in Tutorial.objects.all()])
        return ret

    def queryset(self, request, queryset):
        """Return accounts queryset based on tutorigal group membership."""
        if self.value() is None:
            return queryset
        if self.value() == "Not assigned":
            return queryset.annotate(tg_count=Count("tutorial_group")).filter(tg_count=0)
        return queryset.filter(tutorial_group__pk=self.value())


class CohortListFilter(SimpleListFilter):
    """A filter for selecting student accounts sorted by surname."""

    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Cohort"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "cohort"

    def lookups(self, request, model_admin):
        """Return a sorted list of student names."""
        return tuple([(cohort.name, str(cohort)) for cohort in Cohort.objects.all()])

    def queryset(self, request, queryset):
        """Return the object with a cohort if the right name."""
        # Compare the requested value (either '80s' or '90s')
        # to decide how to filter the queryset.
        fields = [f.name for f in queryset.model._meta.get_fields()]
        if self.value() is None:
            return queryset
        if "modules" in fields:
            return (
                queryset.annotate(module_cohort_name=F("modules__year__name"))
                .filter(module_cohort_name=self.value())
                .distinct()
            )
        return queryset


site.unregister(Group)

# Register your models here.


@register(Year)
class YearAdmin(ImportExportModelAdmin):
    """Admin interface for managing student year objects."""

    list_display = ("id", "name", "status", "level")
    list_filter = list_display[1:]
    search_fields = ["name"]
    list_editable = list_display[1:]

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return YearResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return YearResource


@register(Programme)
class ProgrammeAdmin(ImportExportModelAdmin):
    """Admin interface for Programme Objects."""

    list_display = ("name", "code")
    list_filter = list_display
    search_fields = list_filter

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return ProgrammeResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return ProgrammeResource


@register(Cohort)
class CohortAdmin(ImportExportModelAdmin):
    """Minimal Cohort Admin Interface."""

    search_fields = ["name"]
    actions = ["create_tutorial_sessions"]

    @action(description="Create tutorial sessions")
    def create_tutorial_sessions(self, request, queryset):
        """Create the standard semester-one and semester-two sessions for selected cohorts."""
        # Local import avoids coupling the accounts app's model imports to tutorial models.
        # external imports
        from tutorial.models import Session

        created_count = 0
        updated_count = 0
        for cohort in queryset:
            try:
                created, updated = Session.create_for_cohort(cohort)
            except ValueError as error:
                self.message_user(request, str(error), messages.ERROR)
                continue
            created_count += created
            updated_count += updated
        self.message_user(
            request,
            f"Created {created_count} and updated {updated_count} tutorial session(s).",
            messages.SUCCESS,
        )

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return CohortResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return CohortResource


@register(School)
class SchoolAdmin(ImportExportModelAdmin):
    """Minimal School Admin Interface."""

    search_fields = ["name", "code"]

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return SchoolResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return SchoolResource


@register(Section)
class SectionAdmin(ImportExportModelAdmin):
    """Minimal Cohort Admin Interface."""

    list_display = ["name", "group_code", "group_set", "self_enrol"]
    search_fields = ["name", "group_code", "group_set", "description"]
    actions = ["export_groups"]

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return SectionResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return SectionResource

    @action(description="Export Minerva Groups")
    def export_groups(self, request, queryset):
        """Action to export a Minerva groups csv file."""

        def rows(queryset):
            """Generate CSV rows for streaming response."""
            csvfile = StringIO()
            csvwriter = csv.writer(csvfile)

            def read_and_flush():
                """Read CSV buffer content and flush it."""
                csvfile.seek(0)
                data = csvfile.read()
                csvfile.seek(0)
                csvfile.truncate()
                return data

            queryset = queryset.annotate(
                enrol_ok=Case(When(self_enrol=True, then=Value("Y")), When(self_enrol=False, then=Value("N")))
            )
            csvwriter.writerow(["Group Code", "Title", "Description", "Group Set", "Self Enroll"])
            yield read_and_flush()

            for row in queryset.all():
                csvwriter.writerow(
                    [getattr(row, attr, "") for attr in ["group_code", "name", "description", "group_set", "enrol_ok"]]
                )
                yield read_and_flush()

        response = StreamingHttpResponse(rows(queryset), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="Minerva {self.model.__name__}s.csv"'

        return response


try:
    site.unregister(Account)
except sites.NotRegistered:
    pass


@register(ImpersonationLog)
class ImpersonationLogAdmin(ModelAdmin):
    """Read-only audit history for superusers."""

    list_display = ("actor_username", "target_username", "started_at", "ended_at")
    search_fields = ("actor_username", "target_username")
    readonly_fields = list_display

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@register(Account)
class AccountAdmin(ImportExportMixin, UserAdmin):
    """Sectioned Admin interface for Account Objects."""  # TODO: Add Tabs if Baton allows it

    form = UserAdminForm

    fieldsets = (
        (
            _("Personal info"),
            {
                "fields": [
                    ("username", "number"),
                    ("title", "first_name", "givenName", "last_name"),
                    ("school", "email"),
                    ("programme", "registration_status", "year", "section"),
                ],
                "classes": [
                    "order-0",
                    "baton-tabs-init",
                    "baton-tab-inline-attribute",
                    "baton-tab-fs-permissions",
                    "baton-tab-fs-dates",
                ],
            },
        ),
        (
            _("Permissions"),
            {
                "fields": (
                    ("is_active", "update_vitals", "override_vitals"),
                    ("is_staff", "is_superuser"),
                    "groups",
                    "user_permissions",
                ),
                "classes": ("tab-fs-permissions",),
            },
        ),
        (
            _("Important dates"),
            {
                "fields": (("last_login", "date_joined"),),
                "classes": ("tab-fs-dates",),
            },
        ),
    )
    list_per_page = 250
    list_display = [
        "username",
        "first_name",
        "givenName",
        "last_name",
        "number",
        "year",
        "programme",
        "is_staff",
        "tutorial",
        "section",
        "activity_score",
    ]
    list_editable = ["number", "programme", "is_staff"]
    list_filter = (
        "groups",
        CohortListFilter,
        ("module_enrollments__module", RelatedOnlyFieldListFilter),
        "programme",
        "year",
        "is_staff",
        "is_superuser",
        "is_active",
        "section",
        TutorialListFilter,
    )
    search_fields = (
        "username",
        "first_name",
        "givenName",
        "last_name",
        "groups__name",
        "programme__name",
        "section__name",
        "number",
    )
    list_select_related = ("year", "programme", "section")
    actions = ["rebuild_vitals", "export_roster", "export_lab_groups", "export_tutorial_groups"]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        """Load permission labels without querying their content types one by one."""
        formfield = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == "user_permissions" and formfield is not None:
            formfield.queryset = formfield.queryset.select_related("content_type")
        return formfield

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return UserResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return UserResource

    def tutorial(self, obj):
        """List the tutorial group for this student."""
        return obj.tutorial_group.all().first()

    @action(description="Export Gradescope roster")
    def export_roster(self, request, queryset):
        """Action to export Gradescope Roster file."""

        def rows(queryset):
            """Generate CSV rows for streaming response."""
            csvfile = StringIO()
            csvwriter = csv.writer(csvfile)

            def read_and_flush():
                """Read CSV buffer content and flush it."""
                csvfile.seek(0)
                data = csvfile.read()
                csvfile.seek(0)
                csvfile.truncate()
                return data

            csvwriter.writerow(["First Name", "Last Name", "SID", "Email", "Role", "Section", "Section 2"])
            yield read_and_flush()

            queryset = queryset.annotate(group=F("groups__name"), sect=F("section__name"))
            for row in queryset.all():
                csvwriter.writerow(
                    [
                        getattr(row, attr, "")
                        for attr in ["first_name", "last_name", "number", "email", "group", "sect", "tutorial_code"]
                    ]
                )
                yield read_and_flush()

        response = StreamingHttpResponse(rows(queryset), content_type="text/csv")
        response["Content-Disposition"] = f"attachment; filename={self.model.__name__} Roster.csv"

        return response

    def _export_minerva_groups(self, queryset, group_expression, group_set_expression, filename):
        """Build a Minerva group-membership CSV response."""

        def rows(queryset):
            """Generate CSV rows for streaming response."""
            csvfile = StringIO()
            csvwriter = csv.writer(csvfile)

            def read_and_flush():
                """Read CSV buffer content and flush it."""
                csvfile.seek(0)
                data = csvfile.read()
                csvfile.seek(0)
                csvfile.truncate()
                return data

            csvwriter.writerow(["Group Code", "User Name", "Student Id", "First Name", "Last Name", "Group Set"])
            yield read_and_flush()

            queryset = queryset.annotate(group=group_expression, group_set=group_set_expression)
            for row in queryset.all():
                csvwriter.writerow(
                    [
                        getattr(row, attr, "")
                        for attr in ["group", "username", "number", "first_name", "last_name", "group_set"]
                    ]
                )
                yield read_and_flush()

        response = StreamingHttpResponse(rows(queryset), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

        return response

    @action(description="Export Minerva Lab Groups")
    def export_lab_groups(self, request, queryset):
        """Export selected accounts' lab-group memberships."""
        return self._export_minerva_groups(
            queryset,
            F("section__group_code"),
            F("section__group_set"),
            f"{self.model.__name__} Lab Groups.csv",
        )

    @action(description="Export Minerva Tutorial Groups")
    def export_tutorial_groups(self, request, queryset):
        """Export selected accounts' tutorial-group memberships."""
        # external imports
        from tutorial.resources import MINERVA_TUTORIAL_GROUP_SET

        return self._export_minerva_groups(
            queryset,
            F("tutorial_group_assignment__tutorial__code"),
            Value(MINERVA_TUTORIAL_GROUP_SET),
            f"{self.model.__name__} Tutorial Groups.csv",
        )

    @action(description="Rebuild VITALs results")
    def rebuild_vitals(self, request, queryset):
        """Remove all the VITAL results and then rebuild them from test results."""
        accounts = queryset.exclude(override_vitals=True)
        accounts = list(accounts.values_list("pk", flat=True))
        update_specified_users.delay(accounts)

        self.message_user(request, f"Rebuilding VITALs results for {len(accounts)} account(s).", messages.SUCCESS)


@register(TermDate)
class TermDateAdmin(ImportExportModelAdmin):
    """Admin interface class for TermDates."""

    list_display = ["id", "cohort", "week", "start"]
    list_filter = [CohortListFilter, "week", "start"]
    list_editable = ["cohort", "week", "start"]
    search_fields = ["cohort__name"]
    list_select_related = ("cohort",)

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return TermDateResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return TermDateResource


@register(AccountGroup)
class ImportExportGroupAdmin(ImportExportMixin, GroupAdmin):
    """Rather Minimal Group Admin interface."""

    def get_export_resource_class(self):
        """Return the class for exporting objects."""
        return GroupResource

    def get_import_resource_class(self):
        """Return the class for importing objects."""
        return GroupResource
