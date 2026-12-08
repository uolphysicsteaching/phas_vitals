"""Import Export Admin Resources for the minerva app models."""

# Python imports
import logging
import re

# Django imports
from django.apps import apps
from django.db.models import Q

# external imports
import numpy as np
from accounts.models import Account, School
from accounts.resource import AccountsWidget, AccountWidget, SchoolWidget
from import_export import fields, resources, widgets

# app imports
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

logger = logging.getLogger(__name__)
# Register your models here.


class VITALsWidget(widgets.ManyToManyWidget):
    """Import and export test VITALs using module-qualified identifiers."""

    def __init__(self, model, separator=None, field=None, **kwargs):
        """Handle converting model from string to model instance."""
        if isinstance(model, str):
            app, model = model.split(".")
            model = apps.get_model(app, model)
        super().__init__(model, separator, field, **kwargs)

    def clean(self, value, row=None, **kwargs):
        """Resolve semicolon-separated ``module code:VITAL_ID`` references."""
        if not value:
            return self.model.objects.none()
        if isinstance(value, str):
            values = [item.strip() for item in value.split(self.separator) if item.strip()]
        else:
            values = [value]
        ret = []
        for imported_value in values:
            if not isinstance(imported_value, str) or ":" not in imported_value:
                raise ValueError(f"Expected a VITAL reference in MODULE_CODE:VITAL_ID format; got {imported_value!r}.")
            module_code, vital_id = (part.strip() for part in imported_value.split(":", maxsplit=1))
            if not module_code or not vital_id:
                raise ValueError(f"Expected a VITAL reference in MODULE_CODE:VITAL_ID format; got {imported_value!r}.")
            query = Q(module__code=module_code, VITAL_ID=vital_id)
            try:
                ret.append(self.model.objects.get(query))
            except self.model.DoesNotExist as exc:
                raise self.model.DoesNotExist(
                    f"Could not find a VITAL matching module code {module_code!r} and VITAL_ID {vital_id!r}."
                ) from exc
            except self.model.MultipleObjectsReturned as exc:
                raise self.model.MultipleObjectsReturned(
                    f"Multiple VITALs matched module code {module_code!r} and VITAL_ID {vital_id!r}."
                ) from exc
        return ret

    def render(self, value, obj=None, **kwargs):
        """Render using natural keys."""
        if value is None:
            return ""
        ids = [f"{obj.module.code}:{obj.VITAL_ID}" for obj in value.all()]
        return self.separator.join(ids)


class TestCategoryWidget(widgets.ForeignKeyWidget):
    """Import export ediget that looks up Test categories in module aware ways."""

    def clean(self, value, row=None, *args, **kwargs):
        """Do a lookup attempting to match code or name."""
        if not value:
            return None
        if match := re.match(r"^(?P<text>[^(]+)\((?P<code>[^\)]+)\)$", value):
            text = match.groupdict()["text"].strip()
            code = match.groupdict()["code"].strip()
            query = Q(module__code=code, text=text)
        else:
            query = Q(text=value.strip())
        qs = TestCategory.objects.filter(query)
        if qs.count() < 1:
            return None
        return qs.last()

    def render(self, value, obj=None, **kwargs):
        """Return text and module code when rendering."""
        if value is None:
            return ""
        return f"{value.text} ({value.module.code})"


class ModuleResource(resources.ModelResource):
    """Import Export Resource for Module objects."""

    class Meta:
        model = Module
        fields = (
            "id",
            "uuid",
            "courseId",
            "year",
            "semester",
            "level",
            "exam_code",
            "school",
            "code",
            "name",
            "description",
            "module_leader",
            "team_members",
        )
        import_id_fields = ["id"]

    module_leader = fields.Field(
        column_name="module_leader",
        attribute="module_leader",
        widget=AccountWidget("accounts.Account", "display_name"),
    )
    team_members = fields.Field(
        column_name="team_members",
        attribute="team_members",
        widget=AccountsWidget("accounts.Account", ";", "display_name"),
    )
    school = fields.Field(
        column_name="school",
        attribute="school",
        widget=SchoolWidget(School, "code"),
    )


class TestResource(resources.ModelResource):
    """Import Export Resource for Test objects."""

    class Meta:
        model = Test
        fields = (
            "id",
            "test_id",
            "module",
            "name",
            "category",
            "description",
            "externalGrade",
            "score_possible",
            "passing_score",
            "grading_due",
            "release_date",
            "recommended_date",
            "grading_attemptsAllowed",
            "VITALS",
            "locked",
        )
        import_id_fields = ["id"]

    module = fields.Field(
        column_name="module",
        attribute="module",
        widget=widgets.ForeignKeyWidget(Module, "code"),
    )

    category = fields.Field(
        column_name="category",
        attribute="category",
        widget=TestCategoryWidget(TestCategory, "text"),
    )

    VITALs = fields.Field(
        column_name="VITALS", attribute="VITALS", widget=VITALsWidget("vitals.vital", separator=";", field="VITAL_ID")
    )

    def before_import_row(self, row, row_number=None, **kwargs):
        """Pre-process row data before importing test.

        Args:
            row (dict): The row data dictionary.
            row_number (int): The row number in the dataset.

        Keyword Parameters:
            **kwargs: Additional keyword arguments.
        """
        logger.debug(f"{row=}")
        super().before_import_row(row, row_number=row_number, **kwargs)
        if not row["test_id"]:
            row["test_id"] = f"_{np.random.randint(1E6)}_X"


class TestCategoryResource(resources.ModelResource):
    """Import Export Resource for Test Categories"""

    class Meta:
        model = TestCategory
        fields = ["id", "module", "text", "category_id"]
        import_id_fields = ["id"]

    module = fields.Field(
        column_name="module",
        attribute="module",
        widget=widgets.ForeignKeyWidget(Module, "code"),
    )


class GradebookColumnResource(resources.ModelResource):
    """Import-Export resource for Gradebook columns."""

    class Meta:
        model = GradebookColumn
        fields = ("gradebook_id", "name", "test", "category", "module")
        import_id_fields = ["gradebook_id"]

    test = fields.Field(
        column_name="test",
        attribute="test",
        widget=widgets.ForeignKeyWidget(Test, "test_id"),
    )

    module = fields.Field(
        column_name="module",
        attribute="module",
        widget=widgets.ForeignKeyWidget(Module, "code"),
    )

    category = fields.Field(
        column_name="category",
        attribute="category",
        widget=None,
    )

    def before_input_row(self, row, **kwargs):
        """Get the module instance and then get the matching tests."""
        module = row.get("module")
        category = row.get("category")
        try:
            module = Module.ovbjects.get(code=module)
            module.create_test_categories_from_json()
        except (Module.DoesNotExist, Module.MultipleObjectsReturned):
            raise Module.DoesNotExist(f"Cannot get a unique module with code {module}")
        category, _ = TestCategory.objects.get(module=module, test=category)
        row["category"] = category.pk


class Test_ScoreResource(resources.ModelResource):
    """Import Export Resource for Test_Score objects."""

    class Meta:
        model = Test_Attempt
        fields = (
            "user",
            "test",
            "status",
            "text",
            "score",
        )
        import_id_fields = ["id"]

    user = fields.Field(
        column_name="user",
        attribute="user",
        widget=AccountWidget("accounts.Account", "display_name"),
    )

    test = fields.Field(
        column_name="test",
        attribute="test",
        widget=widgets.ForeignKeyWidget(Test, "test_id"),
    )


class Test_AttemptResource(resources.ModelResource):
    """Import Export Resource for Test_Attempt objects."""

    class Meta:
        model = Test_Attempt
        fields = (
            "attempt_id",
            "test_entry",
            "status",
            "text",
            "score",
            "created",
            "attempted",
            "modified",
        )
        import_id_fields = ["attempt_id"]

    test_entry = fields.Field(
        column_name="test_entry",
        attribute="test_entry",
        widget=widgets.ForeignKeyWidget(Test_Score, "id"),
    )


class StatusCodeResource(resources.ModelResource):
    """Import-Export resource for Status Codes."""

    class Meta:
        model = StatusCode
        fields = ("code", "explanation", "capped", "valid", "resit", "level")
        import_id_fields = ["code"]


class ModuleEnrollmentReource(resources.ModelResource):
    """Import Export Resource for ModuleEnrollments."""

    class Meta:
        model = ModuleEnrollment
        fields = ("module", "student", "status")
        import_id_fields = ["module", "student"]

    student = fields.Field(
        column_name="student",
        attribute="student",
        widget=AccountWidget(Account, "display_name"),
    )

    module = fields.Field(
        column_name="module",
        attribute="module",
        widget=widgets.ForeignKeyWidget(Module, "code"),
    )

    status = fields.Field(
        column_name="status",
        attribute="status",
        widget=widgets.ForeignKeyWidget(StatusCode, "code"),
    )

    def import_row(self, row, instance_loader, using_transactions=True, dry_run=False, **kwargs):
        """Match up bad fields."""
        if "module" not in row and ("Subject_Code" in row and "Module_No" in row):
            row["module"] = row["Subject_Code"].strip() + str(row["Module_No"])
        if "student" not in row and "Student_ID" in row:
            row["student"] = row["Student_ID"]
        if "status" not in row and "RSTS_Code" in row:
            row["status"] = row["RSTS_Code"]
        return super().import_row(row, instance_loader, using_transactions=True, dry_run=False, **kwargs)
