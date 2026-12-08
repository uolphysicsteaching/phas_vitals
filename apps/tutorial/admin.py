# Python imports
import csv
from io import StringIO

# Django imports
from django import forms
from django.contrib.admin import (
    ModelAdmin,
    RelatedOnlyFieldListFilter,
    SimpleListFilter,
    StackedInline,
    action,
    register,
)
from django.http import StreamingHttpResponse

# external imports
from accounts.models import Account
from import_export.admin import ImportExportModelAdmin
from util.admin import (
    CohortListFilter,
    StaffListFilter,
    StudentListFilter,
    add_inlines,
)

# app imports
from . import resources
from .forms import TutorialAssignmentForm
from .models import (
    Answer,
    Attendance,
    Meeting,
    MeetingAttendance,
    MeetingQuestion,
    Question,
    Session,
    SessionType,
    Tutorial,
    TutorialAssignment,
)


def title(t):
    """Make t into Title case."""
    return t.title()


class TutorialListFilter(SimpleListFilter):
    """Admin Filter for Tutorials."""

    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Tutorial Group"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "tutorial"

    def lookups(self, request, model_admin):
        """Return a sorted list of Tutor group names.

        Returns:
            (tuple): A tuple of (code, display_string) tuples for tutorial options.
        """
        tutorials = Tutorial.objects.all().order_by("-cohort__name", "code").values_list("code", "code")
        return tuple(tutorials)

    def queryset(self, request, queryset):
        """Return the object with a student of the right username."""
        # Compare the requested value (either '80s' or '90s')
        # to decide how to filter the queryset.
        if self.value() is None:
            return queryset
        fields = [f.name for f in queryset.model._meta.get_fields()]
        if "tutorial_group" in fields:
            return queryset.filter(tutorial_group__code=self.value())
        elif "tutorial" in fields:
            return queryset.filter(tutorial__code=self.value())
        elif "student" in fields:
            return queryset.filter(student__tutorial_group__code=self.value())
        else:
            raise ValueError(f"Can't work out field for {fields}")


@register(TutorialAssignment)
class TutorialAssignmentAdmin(ImportExportModelAdmin):
    """Admin class for Tutorial Assignment."""

    list_display = ("tutorial", "student")
    list_filter = (
        ("tutorial__cohort", RelatedOnlyFieldListFilter),
        ("tutorial__tutor", RelatedOnlyFieldListFilter),
        ("student__module_enrollments__module", RelatedOnlyFieldListFilter),
        "tutorial",
        StudentListFilter,
    )
    search_fields = [
        "student__first_name",
        "student__last_name",
        "student__givenName",
        "student__username",
        "student__number",
        "tutorial__code",
        "tutorial__tutor__last_name",
    ]
    list_select_related = ("tutorial", "tutorial__tutor", "student")
    form = TutorialAssignmentForm

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.TutorialAssignmentResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.TutorialAssignmentResource


class TutorialAdminForm(forms.ModelForm):
    """Form for managing tutorial groups."""

    class Meta:
        """Form metadata for Tutorial model."""

        model = Tutorial
        exclude = []

    def __init__(self, *args, **kwargs):
        """Limit tutor to the correct queryset."""
        super().__init__(*args, **kwargs)
        self.fields["tutor"].queryset = self.fields["tutor"].queryset.order_by("last_name", "first_name")


class TutorialAdminInlineForm(forms.ModelForm):
    """Inline admin form class for tutorial groups."""

    class Meta:
        """Form metadata for Tutorial inline editing."""

        model = Tutorial
        exclude = ("tutor",)


class TutorialAssignmentInlineForm(forms.ModelForm):
    """Inline admin form class for Tutorial Assignment."""

    class Meta:
        """Form metadata for TutorialAssignment inline editing."""

        model = TutorialAssignment
        exclude = ("tutorial",)


class AltTutorialAssignmentInlineForm(forms.ModelForm):
    """Inline admin form class for Tutorial Assignment."""

    class Meta:
        """Form metadata for alternative TutorialAssignment inline editing."""

        model = TutorialAssignment
        fields = ("tutorial", "student")


class TutorialAdminInline(StackedInline):
    """Inline admin class for Tutorial Group."""

    model = Tutorial
    verbose_name = "Tutorial Group"
    extra = 1
    max_num = 2
    form = TutorialAdminInlineForm
    fk_name = "tutor"
    show_change_link = True


class TutorialAssignmentInline(StackedInline):
    """Inline admin class for tutorial assignment."""

    model = TutorialAssignment
    verbose_name = "Tutee"
    verbose_name_plural = "Tutees"
    extra = 1
    form = TutorialAssignmentInlineForm
    show_change_link = True


class AltTutorialAssignmentInline(StackedInline):
    """Inline admin class for tutorial assignment."""

    model = TutorialAssignment
    verbose_name = "Tutor"
    extra = 0
    form = AltTutorialAssignmentInlineForm
    autocomplete_fields = ("tutorial",)
    readonly_fields = ("student",)
    show_change_link = True

    def get_queryset(self, request):
        """Load the tutorial and tutor used by the row label in one query."""
        return super().get_queryset(request).select_related("student", "tutorial", "tutorial__tutor")


add_inlines(Account, AltTutorialAssignmentInline, "tutorial_group_assignment")


@register(Tutorial)
class TutorialAdmin(ImportExportModelAdmin):
    """Tutorial admin class."""

    list_display = ("code", "tutor", "numStudents", "cohort")
    list_filter = (StaffListFilter, CohortListFilter)
    search_fields = [
        "tutor__first_name",
        "tutor__last_name",
        "tutor__username",
        "cohort__name",
        "code",
        "students__number",
    ]
    list_select_related = ("tutor", "cohort")
    actions = ("export_minerva_groups",)

    form = TutorialAdminForm
    inlines = (TutorialAssignmentInline,)

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.TutorialsResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.TutorialsResource

    @action(description="Export Minerva Groups")
    def export_minerva_groups(self, request, queryset):
        """Export selected tutorial groups in the Minerva group CSV format."""

        def rows():
            """Stream encoded CSV rows without retaining the full export in memory."""
            csvfile = StringIO()
            writer = csv.writer(csvfile)
            for row in resources.minerva_tutorial_group_rows(queryset):
                writer.writerow(row)
                csvfile.seek(0)
                yield csvfile.read()
                csvfile.seek(0)
                csvfile.truncate()

        response = StreamingHttpResponse(rows(), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="Tutorial Groups.csv"'
        return response


@register(SessionType)
class SessionTypeAdmin(ImportExportModelAdmin):
    """Admin class for tutrial session types."""

    list_display = ("name",)
    list_filter = ("name",)
    search_fields = ("name", "description")

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.SessionTypeResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.SessionTypeResource


@register(Session)
class SessionAdmin(ImportExportModelAdmin):
    """Tutorial Session admin class."""

    list_display = ("cohort", "semester", "name", "start", "end")
    list_filter = (CohortListFilter, "semester", "name", "start", "end")
    search_fields = ("name", "cohort__name")
    list_select_related = ("cohort",)

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.SessionResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.SessionResource


@register(Attendance)
class AttendanceAdmin(ImportExportModelAdmin):
    """Tutorial Attendance Admin Class."""

    list_display = ("student", "session", "type", "score")
    list_filter = (
        StudentListFilter,
        CohortListFilter,
        TutorialListFilter,
        "session",
        "type",
        "score",
    )
    search_fields = (
        "student__first_name",
        "student__last_name",
        "student__username",
        "student__number",
        "session__name",
        "type__name",
    )
    list_select_related = ("student", "session", "session__cohort", "type")

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.AttendanceResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.AttendanceResource


class MeetingQuestionInline(StackedInline):
    """Edit the ordered prompts belonging to a meeting template."""

    model = MeetingQuestion
    extra = 1
    autocomplete_fields = ("question",)
    show_change_link = True


class AnswerInline(StackedInline):
    """Display answers associated with a meeting record."""

    model = Answer
    extra = 0
    autocomplete_fields = ("question",)
    show_change_link = True


@register(MeetingQuestion)
class MeetingQuestionAdmin(ModelAdmin):
    """Manage an ordered question linked to a meeting template."""

    list_display = ("meeting", "position", "question")
    list_filter = ("meeting",)
    search_fields = ("meeting__name", "meeting__module__code", "question__text")
    list_select_related = ("meeting", "meeting__module", "question")
    autocomplete_fields = ("meeting", "question")


@register(Answer)
class AnswerAdmin(ModelAdmin):
    """Manage an answer belonging to a submitted meeting record."""

    list_display = ("attendance", "question")
    list_filter = ("question__type",)
    search_fields = (
        "attendance__student__first_name",
        "attendance__student__last_name",
        "attendance__student__username",
        "attendance__meeting__name",
        "question__text",
    )
    list_select_related = (
        "attendance",
        "attendance__student",
        "attendance__meeting",
        "question",
    )
    autocomplete_fields = ("attendance", "question")


@register(Question)
class QuestionAdmin(ImportExportModelAdmin):
    """Manage reusable meeting prompts."""

    list_display = ("text", "type")
    list_filter = ("type",)
    search_fields = ("text",)


@register(MeetingAttendance)
class MeetingAttendanceAdmin(ImportExportModelAdmin):
    """Admin class for Meeting Attendance."""

    list_display = ("student", "meeting", "status", "flag", "staff", "updated_at")
    list_filter = ("flag", "meeting", "status", "staff", "updated_at")
    search_fields = (
        "student__first_name",
        "student__last_name",
        "student__username",
        "student__number",
        "meeting__name",
    )
    list_select_related = (
        "student",
        "meeting",
        "meeting__module",
        "staff",
    )
    inlines = (AnswerInline,)

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.MeetingAttendanceResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.MeetingAttendanceResource


@register(Meeting)
class MeetingAdmin(ImportExportModelAdmin):
    """Admin class for tutorial meetings."""

    list_display = ("name", "module", "due_semester", "due_week")
    list_filter = ("name", "module", "due_semester", "due_week")
    search_fields = ("name", "module__code", "module__name")
    list_select_related = ("module",)
    inlines = (MeetingQuestionInline,)

    def get_export_resource_class(self):
        """Set the export resource class."""
        return resources.MeetingResource

    def get_import_resource_class(self):
        """Set the import resource class."""
        return resources.MeetingResource
