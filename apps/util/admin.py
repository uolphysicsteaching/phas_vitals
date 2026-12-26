"""Utility Admin Operations."""

# Python imports
import contextlib
from collections.abc import Iterable

# Django imports
from django.apps import apps
from django.contrib import admin, messages
from django.db.models import Model
from django.http import HttpResponseRedirect
from django.shortcuts import resolve_url
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _

# external imports
from accounts.models import Account, Cohort
from import_export.admin import ImportExportModelAdmin

# Import two helper functions and two admin models to inherit our custom model from.
from sitetree.admin import (
    TreeAdmin,
    TreeItemAdmin,
    override_item_admin,
    override_tree_admin,
)

# app imports
from .models import APIKey
from .resources import APIKeyResource, APIKeyTransferResource


def describe(description, type=int):
    """Add a short description to a function."""

    def real_describe(func):
        """Set the description on the function."""
        func.short_description = description
        if issubclass(type, bool):
            func.boolean = True
        return func

    return real_describe


@contextlib.contextmanager
def get_admin(model):
    """Context Manager to edit the admin class for a given model.

    Args:
        model (Model or str):
            Model class to get admin for. If a string, then should be "app.model_name"

    Yields:
        (ModelAdmin):
            Model Admin class.

    Notes:
        After looking up the ModelAdmin class directly from django.contrib.admin.site._registry,
        the ModelAdmin is unregistered from the admin site and returned to the user to adjust. On exit,
        the context manager re-registers the class, thus allowing the class definition to be modified outside
        of the app that created it.

        The lookup of the model by app_label.model_name currently does do an import, so it might still be possible
        to get circular definitions going on.
    """
    if isinstance(model, str):  # Load the correct model
        app_label, model_name = model.split(".")
        model = apps.get_model(app_label, model_name, require_ready=True)
    if not (isinstance(model, type) and issubclass(model, Model)):
        raise TypeError(f"{model} should be a subclass of django.db.models.Model not a {type(model)}")
    if model not in admin.site._registry:
        raise ValueError(f"{model} doesn't have a registered admin yet!")
    ret = admin.site._registry[model].__class__
    admin.site.unregister(model)
    yield ret
    admin.register(model)(ret)


def add_inlines(model, inline, related_name):
    """Patch the model Admin to add the inlines."""
    with get_admin(model) as model_admin:
        model_admin.inlines += (inline,)
        model_admin.fieldsets[0][1]["classes"].append(f"baton-tab-inline-{related_name}")


def add_action(model, action_func):
    """Patch the model admin to add the action."""
    with get_admin(model) as model_admin:
        model_admin.actions += (action_func,)


def patch_admin(model, **kargs):
    """Monkeypatch the admin site of the given model.

    Args:
        model (Model or str):
            Model class to patch the admin site for.

    Keyword Arguments:
        (str : Atrtib)-> Any: value:
            The ModelAdmin Attribute and new Value pairs.

    If the ModelAdmin already has the attribute and it's a collection, then this will try to append,
    update or extend the attribute value with the new one. Otherwise, the attribute value is just replaced.
    """
    with get_admin(model) as model_admin:
        for attr, value in kargs.items():
            old_value = getattr(model_admin, attr, None)
            if isinstance(old_value, dict):
                old_value |= value
            elif isinstance(old_value, tuple):
                new_value = list(old_value)
                if isinstance(value, Iterable):
                    new_value.extend(value)
                else:
                    new_value.append(value)
                setattr(model_admin, attr, tuple(new_value))
            elif isinstance(old_value, list):
                if isinstance(value, Iterable):
                    old_value.extend(value)
                else:
                    old_value.append(value)
            else:
                setattr(model_admin, attr, value)


def safe_referer(request, default="/admin/"):
    """Return a validated local referer URL or a safe fallback."""
    referer = request.META.get("HTTP_REFERER")
    if referer and url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return referer
    return resolve_url(default)


# Register your models here.


# And our custom tree item admin model.
class CustomTreeItemAdmin(TreeItemAdmin):
    """Custom sitetree item admin to add ability to control display groups."""

    fieldsets = (
        (
            _("Basic settings"),
            {
                "classes": (
                    "baton-tabs-init",
                    "baton-tab-fs-basic",
                    "baton-tab-fs-access",
                    "baton-tab-fs-display",
                    "baton-tab-fs-extra",
                ),
                "fields": (
                    "parent",
                    "title",
                    "url",
                ),
            },
        ),
        (
            _("Access settings"),
            {
                "classes": ("tab-fs-access",),
                "fields": (
                    "access_loggedin",
                    "access_guest",
                    "access_restricted",
                    ("access_staff", "access_superuser"),
                    "access_permissions",
                    "access_perm_type",
                    "groups",
                    "not_groups",
                ),
            },
        ),
        (
            _("Display settings"),
            {"classes": ("tab-fs-display",), "fields": ("hidden", "inmenu", "inbreadcrumbs", "insitetree")},
        ),
        (
            _("Additional settings"),
            {"classes": ("tab-fs-extra",), "fields": ("hint", "description", "alias", "urlaspattern")},
        ),
    )

    filter_horizontal = ("access_permissions", "groups", "not_groups")


class CustomTreeAdmin(TreeAdmin):
    """Simple duplicate."""


@admin.register(APIKey)
class APIKeyAdmin(ImportExportModelAdmin):
    """Admin class to manage the API Keys."""

    list_display = ["identifier", "purpose", "short_key", "is_active", "created", "comment"]
    list_filter = ["purpose", "is_active", "created"]
    suit_list_filter_horizontal = list_filter
    search_fields = ["identifier", "comment"]
    filter_horizontal = ("vital_query_modules",)
    actions = ["create_new"]

    @describe("Shortented version of the key value")
    def short_key(self, obj):
        """Shorten the key hex value."""
        return f"{obj.key[:6]}...{obj.key[-6:]}"

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "purpose") if obj else fields

    def has_import_permission(self, request):
        return self.has_change_permission(request) and super().has_import_permission(request)

    def has_export_permission(self, request):
        return self.has_view_or_change_permission(request) and super().has_export_permission(request)

    def get_import_data_kwargs(self, **kwargs):
        return {**super().get_import_data_kwargs(**kwargs), "rollback_on_validation_errors": True}

    def get_import_resource_classes(self, request):
        if self.has_add_permission(request):
            return (APIKeyResource, APIKeyTransferResource)
        return (APIKeyResource,)

    def get_export_resource_classes(self, request):
        if self.has_change_permission(request):
            return (APIKeyResource, APIKeyTransferResource)
        return (APIKeyResource,)

    @admin.action(description="Create new key")
    def create_new(self, request, queryset):
        """Create new API key for each selected object.

        Args:
            request: The HTTP request object.
            queryset: The queryset of selected objects.

        Returns:
            (HttpResponseRedirect): Redirect back to the referring page.
        """
        for _ in queryset.all():
            obj = APIKey.new()
        self.message_user(
            request,
            f"Created API key {obj.identifier}: {getattr(obj, '_plaintext_key', '[hidden]')}",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(safe_referer(request))


override_tree_admin(CustomTreeAdmin)
override_item_admin(CustomTreeItemAdmin)


class StudentListFilter(admin.SimpleListFilter):
    """List Filter for student accou8nts."""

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
        filt = {}
        filt.update({"groups__name": "Student"})
        students = (
            Account.objects.filter(**filt)
            .order_by("last_name", "first_name")
            .values_list("username", "first_name", "last_name")
        )
        return tuple([(username, f"{first} {last}") for username, first, last in students])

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


class StaffListFilter(admin.SimpleListFilter):
    """Filter for staff accounts."""

    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Staff"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "staff"

    def lookups(self, request, model_admin):
        """Return a sorted list of staff names.

        Returns:
            (tuple): A tuple of (username, display_name) tuples for staff options.
        """
        filt = {}
        filt.update({"is_staff": True})
        staff = (
            Account.objects.filter(**filt)
            .order_by("last_name", "first_name")
            .values_list("username", "first_name", "last_name")
        )
        return tuple([(username, f"{first} {last}") for username, first, last in staff])

    def queryset(self, request, queryset):
        """Return the object with a student of the right username."""
        # Compare the requested value (either '80s' or '90s')
        # to decide how to filter the queryset.
        fields = [f.name for f in queryset.model._meta.get_fields()]
        if self.value() is None:
            return queryset
        if "user" in fields:
            return queryset.filter(user__username=self.value())
        elif "tutor" in fields:
            return queryset.filter(tutor__username=self.value())


class CohortListFilter(admin.SimpleListFilter):
    """Filter for students in a cohort."""

    # Human-readable title which will be displayed in the
    # right admin sidebar just above the filter options.
    title = "Cohort"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "cohort"

    def lookups(self, request, model_admin):
        """Return a sorted list of student names."""
        res = Cohort.objects.all()
        return tuple([(x.name, x) for x in res])

    def queryset(self, request, queryset):
        """Return the object with a student of the right username."""
        # Compare the requested value (either '80s' or '90s')
        # to decide how to filter the queryset.
        if self.value() is None:
            return queryset
        fields = [f.name for f in queryset.model._meta.get_fields()]
        if "cohort" in fields:
            return queryset.filter(cohort=self.value())
        elif "user" in fields:
            return queryset.filter(user__cohort=self.value())
        elif "student" in fields:
            return queryset.filter(student__cohort=self.value())
        elif "tutorial" in fields:
            return queryset.filter(tutorial__cohort=self.value())
        else:
            raise ValueError(f"Unknown field in {fields}")
