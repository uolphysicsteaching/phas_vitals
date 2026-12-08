"""Shared access queries for staff academic workflows."""

# Django imports
from django.db.models import Q

# external imports
from accounts.models import Account

# app imports
from .models import Module


def module_role_scope_for_user(user):
    """Return the module-role predicate for a staff user."""
    return Q(module_leader=user) | Q(team_members=user) | Q(school__managers=user)


def role_modules_for_user(user):
    """Return modules for which a user has an explicit academic role."""
    if not getattr(user, "is_authenticated", False):
        return Module.objects.none()
    if user.is_superuser:
        return Module.objects.all()
    return Module.objects.filter(module_role_scope_for_user(user)).distinct()


def scoped_modules_for_user(user):
    """Return modules available through a staff role or one of the user's tutees."""
    if not getattr(user, "is_authenticated", False):
        return Module.objects.none()
    if user.is_superuser:
        return Module.objects.all()
    return Module.objects.filter(
        module_role_scope_for_user(user) | Q(student_enrollments__student__tutorial_group__tutor=user)
    ).distinct()


def scoped_students_for_user(user):
    """Return active students available through a staff role or tutor assignment."""
    if not getattr(user, "is_authenticated", False):
        return Account.students.none()
    if user.is_superuser:
        return Account.students.all()
    return Account.students.filter(
        Q(module_enrollments__module__in=role_modules_for_user(user)) | Q(tutorial_group__tutor=user)
    ).distinct()


def autocomplete_modules_for_user(user):
    """Return modules that the user may discover through an autocomplete."""
    if not getattr(user, "is_authenticated", False):
        return Module.objects.none()
    if user.is_superuser:
        return Module.objects.all()
    if user.is_staff:
        return scoped_modules_for_user(user)
    return Module.objects.filter(student_enrollments__student=user).distinct()


def autocomplete_students_for_user(user):
    """Return students that the user may discover through an autocomplete."""
    if not getattr(user, "is_authenticated", False):
        return Account.students.none()
    if user.is_superuser:
        return Account.students.all()
    if user.is_staff:
        return scoped_students_for_user(user)
    return Account.students.filter(pk=user.pk)


def autocomplete_staff_for_user(user):
    """Return staff contacts associated with students visible to the user."""
    if not getattr(user, "is_authenticated", False):
        return Account.objects.none()
    if user.is_superuser:
        return Account.objects.all()

    students = autocomplete_students_for_user(user)
    modules = autocomplete_modules_for_user(user)
    return Account.objects.filter(
        Q(tutor_groups__students__in=students)
        | Q(_modules__in=modules)
        | Q(_module_teams__in=modules)
        | Q(managed_schools__modules__in=modules)
    ).distinct()
