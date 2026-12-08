"""Staff-facing table of tutorial meeting attendance records."""

# Django imports
from django.db.models import Prefetch
from django.urls import reverse
from django.utils.html import format_html
from django.views.generic import FormView

# external imports
from accounts.models import Account
from django_tables2 import SingleTableMixin
from django_tables2.columns import Column
from django_tables2.paginators import LazyPaginator
from htmx_views.views import HTMXProcessMixin
from minerva.models import ModuleEnrollment
from util.tables import BaseTable
from util.views import IsStaffViewMixin, IsSuperuserViewMixin, RedirectView

# app imports
from ..forms import MeetingModuleSelectForm
from ..models import Meeting, MeetingAttendance, Tutorial


class MeetingAttendanceColumn(Column):
    """Display an accessible, coloured glyph for a meeting attendance record."""

    status_styles = {
        MeetingAttendance.Status.IN_PERSON: ("attendance-in-person", "bi-person-check-fill"),
        MeetingAttendance.Status.ONLINE: ("attendance-online", "bi-camera-video-fill"),
        MeetingAttendance.Status.NO_SHOW: ("attendance-no-show", "bi-person-x-fill"),
    }

    def __init__(self, *, meeting, **kwargs):
        """Configure a vertical, linked meeting heading."""
        attrs = kwargs.pop("attrs", {})
        attrs.update(
            {
                "th": {
                    "class": "vertical meeting-link",
                    "data-url": reverse("tutorial:meeting-detail", kwargs={"pk": meeting.pk}),
                },
                "td": {"class": "text-center"},
            }
        )
        kwargs["attrs"] = attrs
        kwargs["orderable"] = False
        super().__init__(**kwargs)

    def render(self, value):
        """Render the status glyph, linking recorded values to their detail page."""
        if value is None:
            return ""

        status_glyph = ""
        labels = []
        if value.status != MeetingAttendance.Status.NO_CONTACT:
            colour, icon = self.status_styles[value.status]
            status_glyph = format_html(
                '<span class="badge rounded-pill {}"><i class="bi {}" aria-hidden="true"></i></span>',
                colour,
                icon,
            )
            labels.append(value.get_status_display())
        if value.flag:
            status_glyph = format_html(
                '{}<i class="bi bi-flag-fill text-danger ms-1" aria-hidden="true"></i>',
                status_glyph,
            )
            labels.append("Flagged")
        if not status_glyph:
            return ""

        label = "; ".join(labels)
        return format_html(
            '<a href="{}" title="{}" aria-label="{}">{}<span class="visually-hidden">{}</span></a>',
            reverse("tutorial:meeting-attendance-detail", kwargs={"pk": value.pk}),
            label,
            label,
            status_glyph,
            label,
        )


class MeetingAttendanceRow:
    """Expose student details and prefetched attendance records as table values."""

    def __init__(self, student, meetings):
        """Index a student's attendance records by meeting primary key."""
        self.student = student
        self.meetings = meetings
        self.attendance = {record.meeting_id: record for record in student.selected_meeting_records}

    def __getitem__(self, index):
        """Return the student field or meeting record represented by ``index``."""
        match index:
            case "student":
                return self.student
            case "SID" | "number":
                return self.student.number
            case "programme":
                return self.student.programme.name if self.student.programme else ""
            case "tutor":
                tutorial = self.student.tutorial_group.first()
                return tutorial.tutor.initials if tutorial else ""
            case meeting if meeting in self.meetings:
                return self.attendance.get(self.meetings[meeting])
            case _:
                return False


class MeetingAttendanceTable(BaseTable):
    """Display the shared student columns without the enrolment status column."""

    tutor = Column(orderable=False)

    class Meta(BaseTable.Meta):
        """Configure the columns inherited from the shared results table."""

        exclude = ("status",)


class BaseMeetingAttendanceResultsView(SingleTableMixin, HTMXProcessMixin, FormView):
    """Build a module attendance matrix with students as rows and meetings as columns."""

    form_class = MeetingModuleSelectForm
    paginator_class = LazyPaginator
    table_class = MeetingAttendanceTable
    template_name = "tutorial/meeting_attendance_results.html"
    template_name_next_batch = "tutorial/parts/meeting_attendance_results_next_batch.html"
    table_pagination = {"per_page": 10}
    context_table_name = "attendance_results"

    def __init__(self, *args, **kwargs):
        """Initialise the selected module, meetings, and cached student queryset."""
        self.module = None
        self.meetings = []
        self._entries = None
        super().__init__(*args, **kwargs)

    @property
    def entries(self):
        """Cache the students included in the matrix."""
        if self._entries is None:
            self._entries = self.get_entries()
        return self._entries

    def form_valid(self, form):
        """Load the meetings for the selected module and render its matrix."""
        self.module = form.cleaned_data["module"]
        if self.module is not None:
            self.meetings = list(
                Meeting.objects.filter(module=self.module).order_by("due_semester", "due_week", "name")
            )
        self.page = int(self.request.GET.get("page", 1))
        return self.render_to_response(self.get_context_data())

    def get_table_class(self):
        """Construct one dynamic table column per meeting."""
        columns = {meeting.name: MeetingAttendanceColumn(meeting=meeting) for meeting in self.meetings}
        table_class = type("MeetingAttendanceTable", (self.table_class,), columns)
        setattr(table_class._meta, "row_attrs", {"class": "student-link"})
        setattr(table_class._meta, "template_name", "util/table.html")
        return table_class

    def get_context_data(self, **kwargs):
        """Add the selected module to the template context."""
        context = super().get_context_data(**kwargs)
        context["module"] = self.module
        return context

    def get_context_data_next_batch(self, **kwargs):
        """Build context for an HTMX pagination request."""
        return self.get_context_data(**kwargs)

    def get_entries(self):
        """Return the students visible to this role-specific view."""
        raise NotImplementedError("Subclasses must supply a get_entries method.")

    def get_table_data(self):
        """Build lazy table rows from the selected students and meetings."""
        meetings = {meeting.name: meeting.pk for meeting in self.meetings}
        return [MeetingAttendanceRow(student, meetings) for student in self.entries]

    def get_queryset(self):
        """Use the constructed row data instead of a model queryset."""
        return self.get_table_data()

    def attendance_prefetch(self):
        """Return a prefetch limited to attendance for the selected module."""
        records = MeetingAttendance.objects.filter(meeting__module=self.module).select_related("meeting")
        return Prefetch("meeting_records", queryset=records, to_attr="selected_meeting_records")

    def enrolled_students(self):
        """Return active students enrolled on the selected module."""
        enrolments = ModuleEnrollment.objects.filter(module=self.module, active=True).values("id")
        return (
            Account.objects.filter(module_enrollments__in=enrolments)
            .select_related("programme")
            .prefetch_related(
                self.attendance_prefetch(),
                Prefetch("tutorial_group", queryset=Tutorial.objects.select_related("tutor")),
            )
            .order_by("last_name", "first_name")
        )


class ShowAllMeetingAttendanceResultsView(IsSuperuserViewMixin, BaseMeetingAttendanceResultsView):
    """Show meeting attendance for every active student enrolled on the module."""

    def get_entries(self):
        """Return all enrolled students after a module has been selected."""
        if not getattr(self, "page", False):
            return Account.objects.none()
        return self.enrolled_students()


class ShowTutorMeetingAttendanceResultsView(IsStaffViewMixin, BaseMeetingAttendanceResultsView):
    """Show meeting attendance for the current member of staff's tutees."""

    def get_entries(self):
        """Return enrolled students assigned to the current tutor."""
        if not getattr(self, "page", False):
            return Account.objects.none()
        return self.enrolled_students().filter(tutorial_group__tutor=self.request.user)


class ShowMeetingAttendanceResultsView(RedirectView):
    """Dispatch the attendance matrix to its superuser or tutor implementation."""

    superuser_view = ShowAllMeetingAttendanceResultsView
    staff_view = ShowTutorMeetingAttendanceResultsView
