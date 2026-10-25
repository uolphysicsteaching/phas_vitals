# -*- coding: utf-8 -*-
"""Forms for the minerva interacting application."""

# Django imports
from django import forms
from django.db.models import Count, Q
from django.forms.widgets import Select

# external imports
from accounts import lookups  # NoQA force early import of lookups
from dal import autocomplete
from htmx_views.widgets import HTMXSelectWidget
from util.forms import get_mime

# app imports
from . import lookups  # NoQA force early import of lookups
from .access import scoped_modules_for_user
from .models import GradebookColumn, Module, Test, Test_Score, TestCategory


class ScopedModuleFormMixin:
    """Limit a module field to modules available to the supplied user."""

    def __init__(self, *args, user=None, **kwargs):
        """Initialise the form and scope its module choices when a user is supplied."""
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["module"].queryset = self.fields["module"].queryset.filter(
                pk__in=scoped_modules_for_user(user)
            )


class TestImportForm(ScopedModuleFormMixin, forms.Form):
    """Form used to select a module and upload file for importing Full Gradbooks from Minerva."""

    module = forms.ModelChoiceField(queryset=Module.objects.all())

    _pass_files = [  # TODO add code into the view to automatically adapt to these accepted file formats.
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
        "text/csv",
        "application/zip",
        "application/csv",
        "text/plain",
    ]

    upload_file = forms.FileField()

    def clean_upload_file(self):
        """Make sure the file mimetype and extension look ok."""
        content = self.cleaned_data.get("upload_file", False)
        filetype = self.get_mime(content)
        if filetype and filetype not in self._pass_files:
            raise forms.ValidationError(
                "File is not a valid type {} not in {}".format(filetype, ",".join(self._pass_files))
            )
        return content

    @classmethod
    def get_mime(cls, content):
        """Get the mime type of the current file as a string.

        if content is None, use self.content as the file.
        """
        return get_mime(content)


class TestHistoryImportForm(ScopedModuleFormMixin, forms.Form):
    """Form that is for uploading the Gradebook History Log."""

    module = forms.ModelChoiceField(
        queryset=Module.objects.annotate(tests_count=Count("tests")).filter(tests_count__gt=0)
    )

    _pass_files = [
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
        "text/csv",
        "application/zip",
        "application/csv",
        "text/plain",
    ]

    upload_file = forms.FileField()

    def clean_upload_file(self):
        """Check the mime-type and extension to make sure we like this file."""
        content = self.cleaned_data.get("upload_file", False)
        filetype = self.get_mime(content)
        if filetype and filetype not in self._pass_files:
            raise forms.ValidationError(
                "File is not a valid type {} not in {}".format(filetype, ",".join(self._pass_files))
            )
        return content

    @classmethod
    def get_mime(cls, content):
        """Get the mime type of the current file as a string.

        if content is None, use self.content as the file.
        """
        return get_mime(content)


HAS_VITALS = Q(vitals_count__gt=0)
HAS_SUBMODS = Q(sub_mods_count__gt=0)
HAS_TESTS = Q(tests_count__gt=0)


class ModuleSelectForm(ScopedModuleFormMixin, forms.Form):
    """Form that selects a module and immediately updates."""

    module = forms.ModelChoiceField(
        required=False,
        queryset=Module.objects.annotate(
            vitals_count=Count("VITALS"), sub_mods_count=Count("sub_modules"), tests_count=Count("tests")
        )
        .filter(HAS_VITALS | HAS_SUBMODS | HAS_TESTS)
        .order_by("code"),
        widget=Select(attrs={"onChange": "this.form.submit();"}),
    )


class VITALsModuleSelectForm(forms.Form):
    """Form that selects a module and immediately updates."""

    module = forms.ModelChoiceField(
        required=False,
        queryset=Module.objects.annotate(vitals_count=Count("VITALS"), sub_mods_count=Count("sub_modules"))
        .filter(HAS_VITALS)
        .order_by("code"),
        widget=Select(attrs={"onChange": "this.form.submit();"}),
    )


class AssessmentModuleSelectForm(forms.Form):
    """Form that selects a module and immediately updates."""

    module = forms.ModelChoiceField(
        required=False,
        queryset=Module.objects.annotate(tests_count=Count("tests")).filter(HAS_TESTS).order_by("code"),
        widget=Select(attrs={"onChange": "this.form.submit();"}),
    )


class ModuleSelectPlusForm(forms.Form):
    """Form that sel4ects a module and view mode and then updates."""

    module = forms.ModelChoiceField(
        required=False,
        queryset=Module.objects.annotate(tests_count=Count("tests")).filter(HAS_TESTS).order_by("code"),
    )

    mode = forms.ChoiceField(
        choices=[("score", "Test Scores"), ("attempts", "Test Attempts")],
        widget=Select(attrs={"onChange": "this.form.submit();"}),
    )

    type = forms.ModelChoiceField(
        TestCategory.objects.all(),
        widget=HTMXSelectWidget(
            lookup_channel="testcategory", parent="module", attrs={"onChange": "this.form.submit();"}
        ),
    )

    def __init__(self, *args, **kwargs):
        """Prefilter the type of test we're after."""
        super().__init__(*args, **kwargs)

        # Get initial module value from bound data or initial
        module = self.data.get("module") or self.initial.get("module")
        if module:
            try:
                module_id = int(module)
                queryset = self.fields["type"].queryset.filter(module_id=module_id, in_dashboard=True)
                queryset = queryset.annotate(count=Count("tests")).filter(count__gt=0)
                self.fields["type"].queryset = queryset
            except (ValueError, TestCategory.DoesNotExist):
                pass


class ModuleSelectPlotForm(ScopedModuleFormMixin, forms.Form):
    """Form that selects a module and view type and then updates."""

    module = forms.ModelChoiceField(
        required=False,
        queryset=Module.objects.annotate(tests_count=Count("tests")).filter(HAS_TESTS).order_by("code"),
    )

    type = forms.ModelChoiceField(
        TestCategory.objects.all(),
        widget=HTMXSelectWidget(
            lookup_channel="full_testcategory", parent="module", attrs={"onChange": "this.form.submit();"}
        ),
    )

    def __init__(self, *args, **kwargs):
        """Prefilter the type of test we're after."""
        super().__init__(*args, **kwargs)

        # Get initial module value from bound data or initial
        module = self.data.get("module") or self.initial.get("module")
        if module:
            try:
                module_id = int(module)
                cat_query = Q(module_id=module_id, in_dashboard=True)
                try:
                    module = Module.objects.get(id=module_id)
                    cat_query |= Q(module_id__in=module.sub_modules.all())
                except Module.alsDoesNotExist:
                    pass
                queryset = self.fields["type"].queryset.filter(cat_query)
                queryset = queryset.annotate(count=Count("tests"))
                self.fields["type"].queryset = queryset
            except (ValueError, TestCategory.DoesNotExist):
                pass


class Test_ScoreForm(forms.ModelForm):
    """Form with lookup for Test and student fields."""

    class Meta:
        """Form metadata for Test_Score model."""

        model = Test_Score
        fields = "__all__"
        widgets = {
            "test": autocomplete.ModelSelect2(url="minerva:Test_lookup"),
            "user": autocomplete.ModelSelect2(url="accounts:Student_lookup"),
        }


class GradebookColumnForm(forms.ModelForm):
    """Form with lookup for Test field for admining Gradebook columns."""

    class Meta:
        """Form metadata for GradebookColumn model."""

        model = GradebookColumn
        fields = "__all__"


class GradebookColumnChangeListForm(forms.ModelForm):
    """Form for the GradebookColumn changelist that filters Test choices by the row's Module.

    In the admin changelist view, the ``module`` field is not editable, so the
    ``ChainedForeignKey`` widget used by :class:`GradebookColumnForm` cannot determine
    which tests to display.  This form replaces the ``test`` field with a plain
    :class:`~django.forms.ModelChoiceField` whose queryset is limited to tests that
    belong to the same module as the current :class:`GradebookColumn` instance, and
    preselects the current value.

    Attributes:
        test (ModelChoiceField): Override of the ``ChainedForeignKey`` field that uses a
            simple select widget filtered to the instance's module.
    """

    test = forms.ModelChoiceField(
        queryset=Test.objects.none(),
        required=False,
    )

    class Meta:
        """Form metadata for GradebookColumn changelist."""

        model = GradebookColumn
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        """Initialise form, filtering the Test queryset to the instance's module.

        Args:
            *args: Positional arguments forwarded to :class:`~django.forms.ModelForm`.

        Keyword Parameters:
            **kwargs: Keyword arguments forwarded to :class:`~django.forms.ModelForm`.
        """
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.module_id:
            self.fields["test"].queryset = Test.objects.filter(module_id=self.instance.module_id).order_by("name")
