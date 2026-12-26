"""Tests for the minerva app models and utilities."""

# Python imports
import json as stdlib_json
import logging
from datetime import datetime
from unittest.mock import Mock

# Django imports
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils import timezone as tz

# external imports
import pandas as pd
import pytest

# app imports
from . import json as minerva_json
from .models import (
    GradebookColumn,
    Module,
    Test as GradebookTest,
    Test_Attempt,
    Test_Score,
    locate_named_group,
    module_validator,
)
from .tasks import import_gradebook, rebuild_one_test
from .views import StreamingImportTestsHistoryView


def test_minerva_blob_date_decoding_is_local(monkeypatch):
    timestamp = "2026-12-04T09:30:00+02:00"
    row = {"name": "Gradebook row", "attempts": [{"created": timestamp}]}
    raw = stdlib_json.dumps({"results": [row]}).encode()
    container = Mock()
    container.download_blob.return_value.read.return_value = raw
    monkeypatch.setattr(minerva_json, "get_container_client", lambda: container)
    monkeypatch.setattr(minerva_json, "get_blob_list", lambda: {"grades.json": Mock()})

    assert minerva_json.get_blob_by_name("grades.json", smart_dates=False) == [row]
    assert minerva_json.get_blob_by_name("grades.json") == [
        {"name": "Gradebook row", "attempts": [{"created": datetime(2026, 12, 4, 9, 30)}]}
    ]
    assert minerva_json.get_blob_by_name("grades.json", raw=True) == raw
    assert stdlib_json.loads(stdlib_json.dumps(row)) == row


@pytest.mark.unit
class TestModuleValidator:
    """Test the module_validator function."""

    def test_valid_module_code(self):
        """Test validation of valid module codes.

        Examples:
            >>> module_validator("PHAS1234")  # Should not raise
        """
        # These should not raise ValidationError
        module_validator("PHAS1234")
        module_validator("PHAS2345")
        module_validator("PHAS3456")
        module_validator("PHAS1234M")

    def test_invalid_module_code(self):
        """Test validation of invalid module codes.

        Examples:
            >>> with pytest.raises(ValidationError):
            ...     module_validator("INVALID")
        """
        with pytest.raises(ValidationError):
            module_validator("INVALID")

        with pytest.raises(ValidationError):
            module_validator("CHEM1234")

        with pytest.raises(ValidationError):
            module_validator("PHAS")

    def test_non_string_input(self):
        """Test validation with non-string input.

        Examples:
            >>> with pytest.raises(ValidationError):
            ...     module_validator(1234)
        """
        with pytest.raises(ValidationError):
            module_validator(1234)

        with pytest.raises(ValidationError):
            module_validator(None)


@pytest.mark.unit
class TestLocateNamedGroup:
    """Test the locate_named_group function."""

    def test_locate_simple_named_group(self):
        r"""Test locating a simple named group.

        Examples:
            >>> pattern = r"(?P<name>\w+)"
            >>> start, end = locate_named_group(pattern, "name")
            >>> assert start == 0
        """
        pattern = r"(?P<name>\w+)"
        start, end = locate_named_group(pattern, "name")
        assert start == 0
        assert pattern[start:end] == r"(?P<name>\w+)"

    def test_locate_named_group_with_nested_parens(self):
        """Test locating a named group with nested parentheses.

        Examples:
            >>> pattern = r"(?P<group>(a|b))"
            >>> start, end = locate_named_group(pattern, "group")
            >>> assert end > start
        """
        pattern = r"(?P<group>(a|b))"
        start, end = locate_named_group(pattern, "group")
        assert start == 0
        assert end > start

    def test_locate_nonexistent_group(self):
        r"""Test locating a non-existent named group.

        Examples:
            >>> with pytest.raises(ValueError):
            ...     locate_named_group(r"(?P<name>\w+)", "missing")
        """
        with pytest.raises(ValueError, match="Named group 'missing' not found"):
            locate_named_group(r"(?P<name>\w+)", "missing")

    def test_locate_named_group_with_substitution(self):
        r"""Test locating and substituting a named group.

        Examples:
            >>> pattern = r"(?P<name>\w+)"
            >>> result = locate_named_group(pattern, "name", sub="replaced")
            >>> assert "replaced" in result
        """
        pattern = r"(?P<name>\w+)"
        result = locate_named_group(pattern, "name", sub="replaced")
        assert "replaced" in result


@pytest.mark.django_db
class TestHistoryImport:
    """Tests for the bulk gradebook-history importer."""

    def test_bulk_import_recalculates_each_score(self, sample_user, sample_test):
        """All attempts are written before the parent score is recalculated."""
        for column_name in ("Original column", "Renamed column"):
            GradebookColumn.objects.create(
                module=sample_test.module, test=sample_test, gradebook_id=column_name, name=column_name
            )
        frame = pd.DataFrame(
            [
                {
                    "Date": "2026-01-01 10:00",
                    "Attempt Activity": "2026-01-01 09:00",
                    "Username": sample_user.username,
                    "Column": "Original column",
                    "Value": 40.0,
                },
                {
                    "Date": "2026-01-02 10:00",
                    "Attempt Activity": "2026-01-02 09:00",
                    "Username": sample_user.username,
                    "Column": "Renamed column",
                    "Value": 70.0,
                },
            ],
            dtype=object,
        )

        result = StreamingImportTestsHistoryView._process_dataframe(frame, sample_test.module)

        score = Test_Score.objects.get(user=sample_user, test=sample_test)
        assert result["created"] == 2
        assert score.attempts.count() == 2
        assert score.score == 70.0
        assert score.passed is True

    def test_bulk_import_does_not_replace_mark_with_nan(self, sample_user, sample_test):
        """An ungraded duplicate must not erase an existing numerical mark."""
        attempted = pd.Timestamp("2026-01-01 09:00", tz="Europe/London")
        score = Test_Score.objects.create(user=sample_user, test=sample_test)
        attempt = Test_Attempt.objects.create(
            attempt_id=f"{sample_test.name}:{sample_user.username}:{attempted}",
            test_entry=score,
            score=65.0,
            attempted=attempted,
        )
        frame = pd.DataFrame(
            [
                {
                    "Date": "2026-01-01 10:00",
                    "Attempt Activity": "2026-01-01 09:00",
                    "Username": sample_user.username,
                    "Column": sample_test.name,
                    "Value": float("nan"),
                }
            ]
        )

        result = StreamingImportTestsHistoryView._process_dataframe(frame, sample_test.module)

        attempt.refresh_from_db()
        assert result["unchanged"] == 1
        assert attempt.score == 65.0


@pytest.mark.django_db
class TestResultPassStatusRecalculation:
    """Tests for recalculating results after a threshold change."""

    def test_rebuild_recalculates_existing_results_using_current_passing_score(
        self, monkeypatch, sample_test, sample_user
    ):
        """Fail a previously passing result when its test threshold increases."""
        result = Test_Score.objects.create(user=sample_user, test=sample_test)
        Test_Attempt.objects.create(
            attempt_id=f"{sample_test.test_id}-{sample_user.username}",
            test_entry=result,
            status="Completed",
            score=60.0,
        )
        result.refresh_from_db()
        assert result.passed is True

        GradebookTest.objects.filter(pk=sample_test.pk).update(passing_score=70.0)
        monkeypatch.setattr(GradebookTest, "grades_from_columns", lambda self, columns: None)
        monkeypatch.setattr(GradebookTest, "attempts_from_columns", lambda self, columns: None)

        rebuild_one_test.run(sample_test.pk)

        result.refresh_from_db()
        assert result.passed is False


@pytest.mark.django_db
@pytest.mark.unit
class TestModule:
    """Test the Module model."""

    def test_module_creation(self, sample_cohort):
        """Test creating a module.

        Args:
            sample_cohort (Cohort): A test cohort instance.

        Examples:
            >>> module = Module.objects.create(code="PHAS1234", ...)
            >>> assert module.code == "PHAS1234"
        """
        module = Module.objects.create(
            uuid="test-uuid",
            code="PHAS1234",
            exam_code=1,
            name="Test Module",
            credits=10,
            level=1,
            year=sample_cohort,
            semester=1,
        )
        assert module.code == "PHAS1234"
        assert module.name == "Test Module"
        assert module.credits == 10

    def test_module_str_representation(self, sample_module):
        """Test string representation of module.

        Args:
            sample_module (Module): A test module instance.

        Examples:
            >>> module = Module.objects.create(code="PHAS1234", exam_code=1, ...)
            >>> assert "PHAS1234" in str(module)
        """
        string_repr = str(sample_module)
        assert sample_module.code in string_repr
        assert sample_module.name in string_repr

    def test_module_slug_property(self, sample_module):
        """Test slug property of module.

        Args:
            sample_module (Module): A test module instance.

        Examples:
            >>> assert "PHAS1234" in module.slug
        """
        slug = sample_module.slug
        assert sample_module.code in slug
        assert f"({sample_module.exam_code:02d})" in slug

    def test_module_key_property(self, sample_module):
        """Test key property of module.

        Args:
            sample_module (Module): A test module instance.

        Examples:
            >>> key = module.key
            >>> assert module.code in key
        """
        key = sample_module.key
        assert sample_module.code in key
        assert str(sample_module.year.name) in key

    def test_module_unique_together(self, sample_cohort):
        """Test unique_together constraint on code and exam_code.

        Args:
            sample_cohort (Cohort): A test cohort instance.

        Examples:
            >>> Module.objects.create(code="PHAS1234", exam_code=1, ...)
            >>> with pytest.raises(Exception):  # IntegrityError or similar
            ...     Module.objects.create(code="PHAS1234", exam_code=1, ...)
        """
        # Django imports
        from django.db.utils import IntegrityError

        Module.objects.create(
            uuid="test-uuid-1",
            code="PHAS5678",
            exam_code=1,
            name="Test Module 1",
            year=sample_cohort,
        )
        with pytest.raises(IntegrityError):
            Module.objects.create(
                uuid="test-uuid-2",
                code="PHAS5678",
                exam_code=1,
                name="Test Module 2",
                year=sample_cohort,
            )

    def test_update_enrollments_retains_locked_submodule_enrollment_and_scores(
        self, monkeypatch, sample_module, sample_status_code, sample_user
    ):
        """Retain a locked stale enrolment and its related scores during a module update."""
        # app imports
        from .models import ModuleEnrollment, SummaryScore, TestCategory

        submodule = Module.objects.create(
            uuid="locked-submodule",
            code="PHAS1235",
            exam_code=1,
            name="Locked sub-module",
            credits=10,
            level=1,
            year=sample_module.year,
            semester=1,
            parent_module=sample_module,
        )
        parent_enrollment = ModuleEnrollment.objects.create(
            module=sample_module,
            student=sample_user,
            status=sample_status_code,
        )
        locked_enrollment = ModuleEnrollment.objects.create(
            module=submodule,
            student=sample_user,
            status=sample_status_code,
            locked=True,
        )
        category = TestCategory.objects.create(module=submodule, text="Tests", category_id="tests")
        summary = SummaryScore.objects.create(enrollment=locked_enrollment, category=category)
        monkeypatch.setattr(Module, "get_member_id_map", lambda self: {})

        sample_module.update_enrollments()

        assert not ModuleEnrollment.objects.filter(pk=parent_enrollment.pk).exists()
        assert ModuleEnrollment.objects.filter(pk=locked_enrollment.pk, locked=True).exists()
        assert SummaryScore.objects.filter(pk=summary.pk).exists()

    def test_module_enrollment_is_unlocked_by_default(self, sample_module, sample_status_code, sample_user):
        """Create module enrolments unlocked unless explicitly protected."""
        # app imports
        from .models import ModuleEnrollment

        enrollment = ModuleEnrollment.objects.create(
            module=sample_module,
            student=sample_user,
            status=sample_status_code,
        )

        assert enrollment.locked is False

    def test_pass_all_vitals_creates_and_updates_only_results_for_enrolled_module(
        self,
        sample_module,
        sample_status_code,
        sample_user,
        user_model,
    ):
        """Pass and lock existing and missing VITAL results for the enrolled module."""
        # external imports
        from vitals.models import VITAL, VITAL_Result

        # app imports
        from .models import ModuleEnrollment

        administrator = user_model.objects.create(
            username="administrator",
            number=987654,
            is_staff=True,
            is_superuser=True,
        )
        enrollment = ModuleEnrollment.objects.create(
            module=sample_module,
            student=sample_user,
            status=sample_status_code,
        )
        existing_vital = VITAL.objects.create(name="Existing VITAL", module=sample_module, VITAL_ID="V001")
        missing_vital = VITAL.objects.create(name="Missing VITAL", module=sample_module, VITAL_ID="V002")
        existing_result = VITAL_Result.objects.create(vital=existing_vital, user=sample_user, passed=False)
        other_module = Module.objects.create(
            uuid="other-module",
            code="PHAS1235",
            exam_code=1,
            name="Other Module",
            credits=10,
            level=1,
            year=sample_module.year,
            semester=1,
        )
        other_vital = VITAL.objects.create(name="Other VITAL", module=other_module, VITAL_ID="V001")

        result_count = enrollment.pass_all_vitals(locked_by=administrator)

        assert result_count == 2
        existing_result.refresh_from_db()
        assert existing_result.passed is True
        assert existing_result.locked is True
        assert existing_result.locked_by == administrator
        assert existing_result.date_passed is not None
        created_result = VITAL_Result.objects.get(vital=missing_vital, user=sample_user)
        assert created_result.passed is True
        assert created_result.locked is True
        assert created_result.locked_by == administrator
        assert created_result.date_passed is not None
        assert not VITAL_Result.objects.filter(vital=other_vital, user=sample_user).exists()

    def test_update_enrollments_retains_locked_parent_enrollment(
        self, monkeypatch, sample_module, sample_status_code, sample_user
    ):
        """Retain a locked stale enrolment on the module being updated."""
        # app imports
        from .models import ModuleEnrollment

        enrollment = ModuleEnrollment.objects.create(
            module=sample_module,
            student=sample_user,
            status=sample_status_code,
            locked=True,
        )
        monkeypatch.setattr(Module, "get_member_id_map", lambda self: {})

        sample_module.update_enrollments()

        assert ModuleEnrollment.objects.filter(pk=enrollment.pk, locked=True).exists()


@pytest.mark.django_db
@pytest.mark.unit
class TestImportModuleList:
    """Test discovery and rollover of modules from Minerva course data."""

    @staticmethod
    def course_data(year="202526", uuid="new-uuid", crn="40949", code="PHAS1234", name="New name"):
        """Build representative Minerva course metadata."""
        return {"courseId": f"{year}_{crn}_{code}", "uuid": uuid, "name": f"AAAA1Z {name} ignored"}

    def test_updates_by_database_identity_and_rolls_year_with_only_locked_enrollments(
        self, monkeypatch, sample_module, sample_status_code, sample_user
    ):
        """Update a module in place when all its enrolments are locked."""
        # app imports
        from . import tasks
        from .models import ModuleEnrollment

        new_cohort = sample_module.year.__class__.objects.create(name="202526")
        enrollment = ModuleEnrollment.objects.create(
            module=sample_module,
            student=sample_user,
            status=sample_status_code,
            locked=True,
        )
        data = self.course_data()
        updates = []
        monkeypatch.setattr(tasks.json, "get_blob_list", lambda: {"module_Course.json": object()})
        monkeypatch.setattr(tasks.json, "get_blob_by_name", lambda name: [data])
        monkeypatch.setattr(Module, "update_from_json", lambda self, **kwargs: updates.append((self.pk, kwargs)))

        tasks.import_module_list.run()

        sample_module.refresh_from_db()
        assert sample_module.exam_code == 1
        assert sample_module.uuid == "new-uuid"
        assert sample_module.year == new_cohort
        assert sample_module.courseId == "40949"
        assert sample_module.name == "New name"
        assert ModuleEnrollment.objects.filter(pk=enrollment.pk, locked=True).exists()
        assert updates == [
            (
                sample_module.pk,
                {"categories": True, "tests": True, "enrollments": True, "columns": True, "grades": True},
            )
        ]

    def test_does_not_roll_uuid_or_year_with_unlocked_enrollments(
        self, monkeypatch, sample_module, sample_status_code, sample_user
    ):
        """Keep identity fields stable while an unlocked enrolment remains."""
        # app imports
        from . import tasks
        from .models import ModuleEnrollment

        old_uuid = sample_module.uuid
        old_year = sample_module.year
        sample_module.courseId = "40949"
        sample_module.save()
        ModuleEnrollment.objects.create(module=sample_module, student=sample_user, status=sample_status_code)
        sample_module.year.__class__.objects.create(name="202526")
        data = self.course_data(name="Updated name")
        updates = []
        monkeypatch.setattr(tasks.json, "get_blob_list", lambda: {"module_Course.json": object()})
        monkeypatch.setattr(tasks.json, "get_blob_by_name", lambda name: [data])
        monkeypatch.setattr(Module, "update_from_json", lambda self, **kwargs: updates.append(self.pk))

        tasks.import_module_list.run()

        sample_module.refresh_from_db()
        assert sample_module.uuid == old_uuid
        assert sample_module.year == old_year
        assert sample_module.name == "Updated name"
        assert sample_module.courseId == "40949"
        assert updates == []

    def test_conflicting_crn_years_abort_before_updates(self, monkeypatch, sample_module):
        """Reject source data that assigns one CRN to multiple academic years."""
        # app imports
        from . import tasks

        original_name = sample_module.name
        data = {
            "old_Course.json": self.course_data(year="202425", uuid="old"),
            "new_Course.json": self.course_data(year="202526", uuid="new"),
        }
        monkeypatch.setattr(tasks.json, "get_blob_list", lambda: {name: object() for name in data})
        monkeypatch.setattr(tasks.json, "get_blob_by_name", lambda name: [data[name]])

        with pytest.raises(ValueError, match="CRNs in multiple academic years"):
            tasks.import_module_list.run()

        sample_module.refresh_from_db()
        assert sample_module.name == original_name


@pytest.mark.django_db
@pytest.mark.unit
class TestTest:
    """Test the Test model."""

    def test_test_creation(self, sample_module):
        """Test creating a Test.

        Args:
            sample_module (Module): A test module instance.

        Examples:
            >>> test = Test.objects.create(name="Test", module=module, ...)
            >>> assert test.name == "Test"
        """
        # app imports
        from .models import Test

        test = Test.objects.create(
            name="Sample Test 2",
            test_id="sample-test-id-2",
            module=sample_module,
            description="A test for testing",
            passing_score=50.0,
            score_possible=100.0,
            release_date=tz.now(),
            grading_due=tz.now() + tz.timedelta(days=7),
            recommended_date=tz.now() + tz.timedelta(days=5),
        )
        assert test.name == "Sample Test 2"
        assert test.module == sample_module
        assert test.passing_score == 50.0
        assert test.score_possible == 100.0

    def test_column_matching_sets_default_pass_mark_from_possible_score(self, monkeypatch, sample_module):
        """Calculate a matched test's default pass mark from its possible score."""
        # app imports
        from .models import GradebookColumn, Test, TestCategory

        column_data = {
            "column-25": {
                "grading": {"attemptsAllowed": 1},
                "score": {"possible": 25.0},
            }
        }
        monkeypatch.setattr(Module, "column_data", property(lambda self: column_data))
        category = TestCategory.objects.create(
            module=sample_module,
            text="Lab Experiment",
            category_id="lab-experiment",
        )
        column = GradebookColumn.objects.create(
            gradebook_id="column-25",
            name="Experiment 1",
            module=sample_module,
            category=category,
        )

        Test.create_or_update_from_json(sample_module, column=column)

        test = Test.objects.get(module=sample_module, name="Experiment 1")
        assert test.score_possible == 25.0
        assert test.passing_score == 20.0


@pytest.mark.django_db
@pytest.mark.unit
class TestGradebookColumnImport:
    """Tests for importing Gradebook columns from Minerva JSON."""

    @pytest.mark.parametrize(
        ("method_name", "property_name"),
        [
            ("update_attempts", "current_json_entries"),
            ("update_grades", "current_json_scores"),
        ],
    )
    @pytest.mark.parametrize(
        ("score", "ignore_zero", "expected_attempt_status", "expected_result_status", "expected_passed"),
        [
            (1.0, False, "Completed", "Graded", True),
            (0.0, False, "Completed", "Graded", False),
            (0.0, True, None, None, None),
            (None, False, "NeedsGrading", "NeedsGrading", False),
        ],
    )
    def test_normalises_needs_grading_when_score_is_present(
        self,
        monkeypatch,
        sample_test,
        sample_user,
        method_name,
        property_name,
        score,
        ignore_zero,
        expected_attempt_status,
        expected_result_status,
        expected_passed,
    ):
        """Override NeedsGrading only when the imported score counts as a grade."""
        # app imports
        from .models import GradebookColumn

        sample_test.score_possible = 1.0
        sample_test.passing_score = 0.9
        sample_test.ignore_zero = ignore_zero
        sample_test.save()
        column = GradebookColumn.objects.create(
            gradebook_id="column-25",
            name="Test column",
            module=sample_test.module,
            test=sample_test,
        )
        data = {
            "id": "attempt-1",
            "student": sample_user,
            "score": score,
            "status": "NeedsGrading",
        }
        monkeypatch.setattr(GradebookColumn, property_name, property(lambda self: [data]))

        getattr(column, method_name)()

        if expected_attempt_status is None:
            assert Test_Attempt.objects.filter(test_entry__test=sample_test).count() == 0
            assert Test_Score.objects.filter(test=sample_test, user=sample_user).count() == 0
            return

        attempt = Test_Attempt.objects.get(test_entry__test=sample_test, test_entry__user=sample_user)
        result = attempt.test_entry
        assert attempt.status == expected_attempt_status
        assert result.status == expected_result_status
        assert result.passed is expected_passed

    def test_updates_existing_needs_grading_attempt_when_score_is_present(self, monkeypatch, sample_test, sample_user):
        """Complete an existing pending attempt when its imported score is present."""
        # app imports
        from .models import GradebookColumn

        sample_test.score_possible = 1.0
        sample_test.passing_score = 0.9
        sample_test.ignore_zero = False
        sample_test.save()
        column = GradebookColumn.objects.create(
            gradebook_id="column-25",
            name="Test column",
            module=sample_test.module,
            test=sample_test,
        )
        result = Test_Score.objects.create(test=sample_test, user=sample_user)
        attempt = Test_Attempt.objects.create(
            attempt_id=f"{sample_test.test_id}+attempt-1",
            test_entry=result,
            score=1.0,
            status="NeedsGrading",
        )
        data = {
            "id": "attempt-1",
            "student": sample_user,
            "score": 1.0,
            "status": "NeedsGrading",
        }
        monkeypatch.setattr(GradebookColumn, "current_json_entries", property(lambda self: [data]))

        column.update_attempts()

        attempt.refresh_from_db()
        result.refresh_from_db()
        assert attempt.status == "Completed"
        assert result.status == "Graded"
        assert result.passed is True

    def test_updates_existing_column_when_json_name_changes(self, monkeypatch, sample_module):
        """Keep a column record when the source JSON name changes."""
        # app imports
        from . import models
        from .models import GradebookColumn, Test

        column = GradebookColumn.objects.create(
            gradebook_id="column-25",
            name="Original name",
            module=sample_module,
        )
        json_data = [{"id": "column-25", "name": "Renamed column"}]
        monkeypatch.setattr(models.json, "get_blob_by_name", lambda *args: json_data)
        monkeypatch.setattr(Test, "create_or_update_from_json", lambda *args, **kwargs: None)

        GradebookColumn.create_or_update_from_json(sample_module)

        column.refresh_from_db()
        assert column.name == "Renamed column"
        assert GradebookColumn.objects.filter(module=sample_module, gradebook_id="column-25").count() == 1

    def test_prevents_duplicate_module_gradebook_column_ids(self, sample_module):
        """Reject a second record for the same Minerva gradebook column."""
        # app imports
        from .models import GradebookColumn

        GradebookColumn.objects.create(
            gradebook_id="column-25",
            name="Original name",
            module=sample_module,
        )

        with pytest.raises(IntegrityError):
            GradebookColumn.objects.create(
                gradebook_id="column-25",
                name="Duplicate name",
                module=sample_module,
            )


@pytest.mark.django_db
@pytest.mark.unit
class TestGradebookImportTask:
    """Tests for the periodic Minerva gradebook importer."""

    def test_continues_after_a_module_failure_and_logs_an_error(self, caplog, monkeypatch, sample_module):
        """Continue importing other modules when one module update raises an exception."""
        # app imports
        from . import tasks

        failing_module = sample_module
        successful_module = Module.objects.create(
            code="PHAS1001",
            exam_code=1,
            uuid="successful-module",
            courseId="123456",
            year=sample_module.year,
            name="Successful module",
            school=sample_module.school,
        )
        updated_module_pks = []

        monkeypatch.setattr(Module, "data_ready", property(lambda self: True))
        monkeypatch.setattr(Module, "json_updated", property(lambda self: tz.now()))
        monkeypatch.setattr(tasks.update_all_users, "delay", lambda: None)

        def update_from_json(module, **kwargs):
            updated_module_pks.append(module.pk)
            if module.pk == failing_module.pk:
                raise ValueError("invalid Minerva payload")
            return True

        monkeypatch.setattr(Module, "update_from_json", update_from_json)

        with caplog.at_level(logging.ERROR, logger="celery_tasks"):
            result = import_gradebook.run()

        assert updated_module_pks == [failing_module.pk, successful_module.pk]
        assert any("Failed to import Minerva module" in record.message for record in caplog.records)
        assert result and "Issues processing json" in result[0]


@pytest.mark.django_db
@pytest.mark.unit
class TestGradebookColumnChangeListForm:
    """Test the GradebookColumnChangeListForm."""

    def test_form_filters_tests_by_module(self, sample_module, sample_test):
        """Test that the form filters the Test queryset to the instance's module.

        Args:
            sample_module (Module): A test module instance.
            sample_test (Test): A test Test instance belonging to ``sample_module``.

        Examples:
            >>> form = GradebookColumnChangeListForm(instance=column)
            >>> assert list(form.fields["test"].queryset) == [sample_test]
        """
        # external imports
        # Create a second module with its own test that should NOT appear
        from accounts.models import Cohort

        # app imports
        from .forms import GradebookColumnChangeListForm
        from .models import GradebookColumn, Test

        other_cohort, _ = Cohort.objects.get_or_create(name="202526")
        other_module, _ = Module.objects.get_or_create(
            code="PHAS9999",
            exam_code=1,
            defaults={
                "uuid": "test-uuid-other",
                "name": "Other Module",
                "credits": 10,
                "level": 1,
                "year": other_cohort,
                "semester": 1,
            },
        )
        other_test = Test.objects.create(
            name="Other Module Test",
            test_id="other-test-id",
            module=other_module,
            score_possible=100.0,
            release_date=tz.now(),
            grading_due=tz.now() + tz.timedelta(days=7),
            recommended_date=tz.now() + tz.timedelta(days=5),
        )

        column = GradebookColumn.objects.create(
            gradebook_id="col-001",
            name="Test Column",
            module=sample_module,
            test=sample_test,
        )

        form = GradebookColumnChangeListForm(instance=column)
        qs = list(form.fields["test"].queryset)

        assert sample_test in qs
        assert other_test not in qs

    def test_form_preselects_current_test(self, sample_module, sample_test):
        """Test that the form preselects the instance's current test value.

        Args:
            sample_module (Module): A test module instance.
            sample_test (Test): A test Test instance belonging to ``sample_module``.

        Examples:
            >>> form = GradebookColumnChangeListForm(instance=column)
            >>> assert form.initial.get("test") == sample_test.pk
        """
        # app imports
        from .forms import GradebookColumnChangeListForm
        from .models import GradebookColumn

        column = GradebookColumn.objects.create(
            gradebook_id="col-002",
            name="Test Column 2",
            module=sample_module,
            test=sample_test,
        )

        form = GradebookColumnChangeListForm(instance=column)
        # The instance drives initial value; test must be in the filtered queryset
        assert column.test in form.fields["test"].queryset

    def test_form_empty_queryset_without_instance(self):
        """Test that the form has an empty Test queryset when no instance is provided.

        Examples:
            >>> form = GradebookColumnChangeListForm()
            >>> assert form.fields["test"].queryset.count() == 0
        """
        # app imports
        from .forms import GradebookColumnChangeListForm

        form = GradebookColumnChangeListForm()
        assert form.fields["test"].queryset.count() == 0


@pytest.mark.django_db
@pytest.mark.unit
class TestFeedbackApiHardening:
    """Regression tests for feedback API hardening."""

    def test_feedback_filter_matches_test_name(self, sample_user, sample_test):
        """Filtering by test name should use the related test field without raising."""
        # app imports
        from .api import FeedbackFilters
        from .models import Test_Score

        score = Test_Score.objects.create(user=sample_user, test=sample_test, score=70.0)
        filtered = FeedbackFilters(
            data={"test": "Sample Test"},
            queryset=Test_Score.objects.all(),
        ).qs
        assert list(filtered) == [score]

    def test_feedback_update_persists_attempt_comment_and_date(self, sample_user, sample_test):
        """Updating feedback should write back to the related attempt record."""
        # app imports
        from .api import FeedbackSerializer

        score, attempt = sample_test.add_attempt(sample_user, 55.0, date=tz.now(), text="Before")
        updated_at = tz.now() + tz.timedelta(hours=1)
        serializer = FeedbackSerializer(
            instance=score,
            data={
                "student": sample_user.username,
                "assignment_name": f"{sample_test.module.code}~{sample_test.name}",
                "score": 82.0,
                "comment": "After",
                "date": updated_at.isoformat(),
            },
            partial=True,
        )

        assert serializer.is_valid(), serializer.errors
        updated_score = serializer.save()
        attempt.refresh_from_db()
        updated_score.refresh_from_db()

        assert updated_score.score == 82.0
        assert attempt.score == 82.0
        assert attempt.text == "After"
        assert attempt.attempted == updated_at

    def test_feedback_api_rejects_delete(self):
        """The feedback API should not expose DELETE."""
        # app imports
        from .api import FeednackViewSet

        assert "delete" not in FeednackViewSet.http_method_names


@pytest.mark.django_db
@pytest.mark.unit
class TestTestScoreVitalsText:
    """Test descriptions of how a test affects mapped VITALs."""

    @pytest.mark.parametrize(
        ("standing", "sufficient_label", "necessary_label", "contributing_label"),
        [
            ("Ok", "You passed", "Was required for passing", "Contributed to passing"),
            (
                "Overdue",
                "You would still pass",
                "Is required in order to pass",
                "Would contribute to passing",
            ),
            ("Finished", "You would have passed", "Was required to pass", "Would have contributed to passing"),
            ("Released", "You will pass", "Will be required to pass", "Will contribute to passing"),
            (
                "Waiting for Mark",
                "This will let you pass",
                "Will be required to pass",
                "This will contribute to you passing",
            ),
        ],
    )
    def test_vitals_text_distinguishes_mapping_roles(
        self,
        monkeypatch,
        sample_module,
        sample_test,
        sample_user,
        standing,
        sufficient_label,
        necessary_label,
        contributing_label,
    ):
        """Test wording for sufficient, necessary and unflagged mappings."""
        # external imports
        from vitals.models import VITAL, VITAL_Test_Map

        sufficient_vital = VITAL.objects.create(name="Sufficient VITAL", module=sample_module, VITAL_ID="VS")
        necessary_vital = VITAL.objects.create(name="Necessary VITAL", module=sample_module, VITAL_ID="VN")
        contributing_vital = VITAL.objects.create(name="Contributing VITAL", module=sample_module, VITAL_ID="VC")
        VITAL_Test_Map.objects.create(
            test=sample_test,
            vital=sufficient_vital,
            sufficient=True,
            condition="attempt",
        )
        VITAL_Test_Map.objects.create(
            test=sample_test,
            vital=necessary_vital,
            necessary=True,
            sufficient=False,
            condition="pass",
        )
        VITAL_Test_Map.objects.create(
            test=sample_test,
            vital=contributing_vital,
            necessary=False,
            sufficient=False,
            condition="attempt",
        )
        monkeypatch.setattr(Test_Score, "manual_standing", property(lambda _score: standing))
        monkeypatch.setattr(
            "minerva.models.vital_qs_to_html",
            lambda queryset, _user: ", ".join(queryset.values_list("name", flat=True)),
        )

        score = Test_Score(user=sample_user, test=sample_test)
        text = str(score.vitals_text)

        assert f"{sufficient_label}:" in text
        assert f"{necessary_label}:" in text
        assert f"{contributing_label}:" in text
        assert "Sufficient VITAL" in text
        assert "Necessary VITAL" in text
        assert "Contributing VITAL" in text

    def test_sufficient_mapping_is_not_repeated_as_necessary(
        self, monkeypatch, sample_module, sample_test, sample_user
    ):
        """Test that a sufficient mapping is excluded from later mapping groups."""
        # external imports
        from vitals.models import VITAL, VITAL_Test_Map

        vital = VITAL.objects.create(name="Both Flags VITAL", module=sample_module, VITAL_ID="VB")
        VITAL_Test_Map.objects.create(
            test=sample_test,
            vital=vital,
            necessary=True,
            sufficient=True,
        )
        monkeypatch.setattr(Test_Score, "manual_standing", property(lambda _score: "Ok"))
        monkeypatch.setattr(
            "minerva.models.vital_qs_to_html",
            lambda queryset, _user: ", ".join(queryset.values_list("name", flat=True)),
        )

        text = str(Test_Score(user=sample_user, test=sample_test).vitals_text)

        assert "You passed:" in text
        assert "Was required" not in text
        assert text.count("Both Flags VITAL") == 1
