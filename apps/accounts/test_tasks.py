"""Tests for account background tasks."""

# Django imports
from django.db import connection
from django.test.utils import CaptureQueriesContext

# external imports
import pytest


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.0, 0.0),
        (50.0, 50.0),
        (100.0, 100.0),
        (float("nan"), None),
        (float("inf"), None),
        (-0.01, None),
        (100.01, None),
    ],
)
def test_normalise_activity_score(score, expected):
    """Retain only scores accepted by the Account model validator."""
    # external imports
    from accounts.tasks import _normalise_activity_score

    assert _normalise_activity_score(score) == expected


@pytest.mark.django_db
def test_update_all_users_excludes_accounts_without_enrolments(
    monkeypatch, sample_module, sample_status_code, sample_user
):
    """Pass only enrolled accounts to the update engine."""
    # external imports
    from accounts import tasks
    from accounts.models import Account
    from minerva.models import ModuleEnrollment

    unenrolled = Account.objects.create_user(username="unenrolled", number=654321)
    ModuleEnrollment.objects.create(module=sample_module, student=sample_user, status=sample_status_code)
    captured_account_ids = set()

    def capture_accounts(accounts):
        captured_account_ids.update(accounts.values_list("pk", flat=True))

    monkeypatch.setattr(tasks, "_update_engine", capture_accounts)

    tasks.update_all_users.run()

    assert sample_user.pk in captured_account_ids
    assert unenrolled.pk not in captured_account_ids


@pytest.mark.django_db
def test_update_engine_base_query_count_does_not_grow_per_account(
    sample_module, sample_status_code, sample_user, sample_vital
):
    """Batch base relation loading without adding queries for each account."""
    # external imports
    from accounts.models import Account
    from accounts.tasks import _update_engine
    from minerva.models import ModuleEnrollment

    second_user = Account.objects.create_user(username="second-user", number=654322)
    ModuleEnrollment.objects.create(module=sample_module, student=sample_user, status=sample_status_code)
    ModuleEnrollment.objects.create(module=sample_module, student=second_user, status=sample_status_code)

    with CaptureQueriesContext(connection) as single_account_queries:
        _update_engine(Account.objects.filter(pk=sample_user.pk))
    with CaptureQueriesContext(connection) as two_account_queries:
        _update_engine(Account.objects.filter(pk__in=(sample_user.pk, second_user.pk)))

    assert len(two_account_queries) <= len(single_account_queries) + 1, (
        len(single_account_queries),
        len(two_account_queries),
    )


@pytest.mark.django_db
def test_update_engine_recalculates_summary_and_activity_score(
    sample_module, sample_status_code, sample_test, sample_user
):
    """Preserve summary and activity-score results after batching the task."""
    # external imports
    from accounts.models import Account
    from accounts.tasks import _update_engine
    from minerva.models import (
        ModuleEnrollment,
        SummaryScore,
        Test_Attempt,
        Test_Score,
        TestCategory,
    )

    enrollment = ModuleEnrollment.objects.create(
        module=sample_module,
        student=sample_user,
        status=sample_status_code,
    )
    category = TestCategory.objects.create(
        module=sample_module,
        text="Homework",
        category_id="homework",
        in_dashboard=True,
        weighting=1.0,
    )
    sample_test.category = category
    sample_test.save()
    result = Test_Score.objects.create(test=sample_test, user=sample_user)
    Test_Attempt.objects.create(
        attempt_id="completed-attempt",
        test_entry=result,
        status="Completed",
        score=100.0,
    )

    _update_engine(Account.objects.filter(pk=sample_user.pk))

    sample_user.refresh_from_db()
    summary = SummaryScore.objects.get(enrollment=enrollment, category=category)
    assert summary.score == 100.0
    assert sample_user.activity_score == 100.0
