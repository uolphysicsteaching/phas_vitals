# -*- coding: utf-8 -*-
"""Celery tasks for the accounts app."""

# Python imports
import logging
from collections import defaultdict
from pathlib import Path

# Django imports
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import Prefetch, Q

# external imports
import numpy as np
import pandas as pd
from celery import shared_task
from django_auth_adfs.config import provider_config

# app imports
from phas_vitals import celery_app

# app imports
from .models import Account

logger = logging.getLogger("celery_tasks")


def _normalise_activity_score(score):
    """Return a derived activity score only when it is valid for persistence."""
    if np.isfinite(score) and 0.0 <= score <= 100.0:
        return float(score)
    return None


@shared_task()
def update_specified_users(accounts):
    """Rebuild the VITALs for the specified user accounts.

    Find all users with Account.update_vitals==True and:
        1. For each passed test, check that the associated VITALs are marked passed.
        2. recalculate the scores for that user.
        3. save the user record.
    """
    logger.debug("Running update all users task")
    accounts = Account.objects.filter(pk__in=accounts)
    _update_engine(accounts)


@celery_app.task
def update_all_users():
    """Update all users who have at least one module enrolment.

    For each enrolled user:
        1. For each passed test, check that the associated VITALs are marked passed.
        2. Recalculate the scores for that user.
        3. Save the changed activity score.
    """
    accounts = Account.objects.filter(module_enrollments__isnull=False).distinct()
    logger.debug("Running update all users task")
    _update_engine(accounts)


def _update_engine(accounts):
    """Update VITAL results and summary scores for the supplied accounts."""
    ModuleEnrollment = apps.get_model("minerva", "moduleenrollment")
    TestCategory = apps.get_model("minerva", "testcategory")
    SummaryScore = apps.get_model("minerva", "summaryscore")
    VITAL = apps.get_model("vitals", "vital")

    accounts = accounts.distinct()
    valid_categories = list(
        TestCategory.objects.filter(Q(in_dashboard=True) | Q(dashboard_plot=True)).select_related("module")
    )
    valid_category_ids = [category.pk for category in valid_categories]

    # Remove summary scores for categories that are no longer tracked before prefetching them.
    SummaryScore.objects.filter(student__in=accounts).exclude(category_id__in=valid_category_ids).delete()

    # Evaluate each VITAL once for all enrolled accounts in its module instead of once per account.
    vital_list = (
        VITAL.objects.filter(module__student_enrollments__student__in=accounts)
        .prefetch_related("tests_mappings")
        .distinct()
    )
    for vital in vital_list:
        vital_accounts = accounts.filter(module_enrollments__module_id=vital.module_id)
        updated = vital.check_vital_for_queryset(vital_accounts)
        if updated:
            logger.debug("Updated %s VITAL result(s) for %s", updated, vital)

    categories_by_module = defaultdict(list)
    for category in valid_categories:
        categories_by_module[category.module_id].append(category)

    accounts = list(
        accounts.prefetch_related(
            Prefetch(
                "module_enrollments",
                queryset=ModuleEnrollment.objects.select_related("module"),
            ),
            Prefetch(
                "summary_scores",
                queryset=SummaryScore.objects.select_related(
                    "category__module",
                    "enrollment__module",
                    "module",
                    "student",
                ),
            ),
        )
    )
    accounts_to_update = []
    for account in accounts:
        original_activity_score = account.activity_score
        enrollments_by_module = {enrollment.module_id: enrollment for enrollment in account.module_enrollments.all()}
        module_ids = set(enrollments_by_module)
        account_summaries = list(account.summary_scores.all())

        # Drop denormalised summaries that no longer correspond to an enrolment.
        stale_summary_ids = [summary.pk for summary in account_summaries if summary.module_id not in module_ids]
        if stale_summary_ids:
            SummaryScore.objects.filter(pk__in=stale_summary_ids).delete()
            account_summaries = [summary for summary in account_summaries if summary.pk not in stale_summary_ids]

        existing_category_ids = {summary.category_id for summary in account_summaries}
        for module_id, enrollment in enrollments_by_module.items():
            for category in categories_by_module[module_id]:
                if category.pk in existing_category_ids:
                    continue
                summary, _ = SummaryScore.objects.get_or_create(enrollment=enrollment, category=category)
                account_summaries.append(summary)
                existing_category_ids.add(category.pk)

        for summary in account_summaries:
            summary.save()
        try:
            summary_data = np.array(
                [(summary.module.credits, summary.category.weighting, summary.score) for summary in account_summaries]
            ).astype(float)
            if summary_data.size == 0:
                account.activity_score = None
            else:
                summary_data = summary_data[~np.any(np.isnan(summary_data), axis=1)]
                weighting_total = np.nansum(np.nanprod(summary_data[:, :2], axis=1))
                score = np.nansum(np.nanprod(summary_data, axis=1)) / weighting_total if weighting_total else np.nan
                account.activity_score = _normalise_activity_score(score)
        except (FloatingPointError, ValueError, ZeroDivisionError):
            account.activity_score = None
        logger.debug(f"Setting account {account} activity_score {account.activity_score}")
        if original_activity_score != account.activity_score:
            accounts_to_update.append(account)

    if accounts_to_update:
        Account.objects.bulk_update(accounts_to_update, ["activity_score"])


@shared_task()
def update_user_from_graph(user_pk, obo_access_token):
    """Use MSGraph API to update a user account."""
    # At the moment I don't have outgoing msgraph.com I think
    url = "https://graph.microsoft.com/v1.0/me?$select=employeeId,givenName,surname"
    logger.debug(f"Starting MS Graph call for {user_pk}")

    headers = {"Authorization": "Bearer {}".format(obo_access_token)}
    response = provider_config.session.get(url, headers=headers, timeout=30, verify=False)
    logger.debug(f"Got a {response.status_code} - {response.json()}")

    if response.status_code in [400, 401]:
        logger.error(f"MS Graph server returned an error: {response.json()['message']}")
        raise PermissionDenied

    if response.status_code != 200:
        logger.error("Unexpected MS Graph response: {response.content.decode()}")
        raise PermissionDenied

    payload = response.json()

    with transaction.atomic():  # We're in a potential race condition here so use db transactions
        try:
            user = Account.objects.get(pk=user_pk)
        except ObjectDoesNotExist:
            logger.debug("No such user {user_pk} giving up.")
            return

        user.number = int(payload["employeeId"])
        user.last_name = payload["surname"]
        user.givenName = payload["givenName"]
        user.save()


@celery_app.task
def find_unjustified_vitals():
    """Check all accounts for unexpected VITALs and note in a spreadsheet."""
    missing = []
    for account in Account.objects.all():
        logger.debug(f"Checking VITAL results match tests {account.display_name}")
        drop = []
        for vital_r in account.vital_results.all():
            possible_tests = vital_r.vital.tests.all()
            test_attempts = account.test_results.filter(test__in=possible_tests.all())
            if (
                possible_tests.count() > 0
                and test_attempts.count() > 0
                and test_attempts.filter(passed=True).count() > 0
            ):  # passed at least one qualifying test
                continue
            logger.debug(f"Issues with VITAL {vital_r.vital} for {account.display_name}")
            missing.append(
                {
                    "Student": account.display_name,
                    "VITAL": vital_r.vital,
                    "Possible Tests": "\n".join([x.name for x in possible_tests.all()]),
                    "Attempts": "\n".join([str(x) for x in test_attempts.all()]),
                }
            )
            if test_attempts.count() == 0:  # Can drop this Vital Result as untested.
                drop.append(vital_r.pk)
    logger.debug(f"Toal of {len(missing)} unexpected VITAL passes.")
    if drop:
        VITAL_Result = apps.get_model("vitals", "vital_result")
        VITAL_Result.objects.filter(pk__in=drop).delete()
    if not missing:
        return
    datapath = Path(settings.MEDIA_ROOT) / "data" / "Excess_VITALS.xlsx"
    if not datapath.exists():
        df = pd.DataFrame(missing)
        df.to_excel(datapath)
    else:
        df = pd.from_excel(datapath)
        df = pd.concat([df, pd.DataFrame(missing)])
        df.to_excel(datapath)
