# -*- coding: utf-8 -*-
"""Ensure dnb operations happen on post-migrate."""

# Django imports
from django.contrib.auth.models import Permission
from django.contrib.auth.signals import user_logged_out
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import post_migrate
from django.dispatch import receiver
from django.utils import timezone

# app imports
from .models import Account, ImpersonationLog


@receiver(user_logged_out)
def close_impersonation_log(sender, request, **kwargs):
    """Record when the user explicitly signs out of the admin session."""
    if request is not None and (audit_id := request.session.get("impersonation_log_id")):
        ImpersonationLog.objects.filter(pk=audit_id, ended_at__isnull=True).update(ended_at=timezone.now())


@receiver(post_migrate)
def create_custom_permission(sender, **kwargs):
    """Create the permissions needed."""
    content_type = ContentType.objects.get_for_model(Account)
    Permission.objects.get_or_create(
        codename="is_tutor",
        name="Can Update Tutorial Attendance",
        content_type=content_type,
    )
    Permission.objects.get_or_create(
        codename="is_superuser",
        name="Can Review Whole Cohort",
        content_type=content_type,
    )
