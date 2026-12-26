# -*- coding: utf-8 -*-
"""Import-Export Resources for util app."""

from hmac import compare_digest

from django.core.exceptions import ValidationError
from import_export import fields, resources, widgets

# app imports
from .fields import EncryptedTextField
from .models import APIKey


class APIKeyResource(resources.ModelResource):
    """Update metadata for keys already provisioned in this keystore."""

    created = fields.Field(attribute="created", column_name="created", widget=widgets.DateTimeWidget(), readonly=True)
    purpose = fields.Field(attribute="purpose", column_name="purpose", readonly=True)

    class Meta:
        name = "API key metadata"
        model = APIKey
        fields = ("identifier", "purpose", "is_active", "created", "comment")
        export_order = fields
        import_id_fields = ("identifier",)
        skip_unchanged = True
        clean_model_instances = True
        use_transactions = True

    def import_row(self, row, instance_loader, **kwargs):
        # Keep transferred secrets out of the admin's row-level validation and error display.
        secret = row.pop("key", None)
        return super().import_row(row, instance_loader, transfer_secret=secret, **kwargs)

    def before_import_row(self, row, **kwargs):
        identifier = row.get("identifier")
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValidationError({"identifier": "A key ID is required."})
        purpose = row.get("purpose")
        if purpose is not None and purpose not in APIKey.Purpose.values:
            raise ValidationError({"purpose": "Select a valid API key purpose."})

    def after_init_instance(self, instance, new, row, **kwargs):
        if kwargs["transfer_secret"] is not None:
            raise ValidationError("Select the credential transfer resource to import an HMAC secret.")
        if new or not instance.key:
            raise ValidationError({"identifier": "Provision this key or use a credential transfer before importing metadata."})
        if row.get("purpose", instance.purpose) != instance.purpose:
            raise ValidationError({"purpose": "The key ID has a different purpose on this site."})

    def do_instance_save(self, instance, is_create):
        if is_create:
            super().do_instance_save(instance, is_create)
        else:
            instance.save(update_fields=("is_active", "comment"))


class APIKeyTransferResource(APIKeyResource):
    """Transfer an HMAC secret alongside its public identifier."""

    key = fields.Field(attribute="key", column_name="key", readonly=True)

    class Meta(APIKeyResource.Meta):
        name = "API key credential transfer (includes HMAC secrets)"
        fields = ("identifier", "key", "purpose", "is_active", "created", "comment")
        export_order = fields
        skip_html_diff = True

    def after_init_instance(self, instance, new, row, **kwargs):
        secret = kwargs["transfer_secret"]
        if not isinstance(secret, str) or not secret.strip() or secret.startswith(EncryptedTextField.prefix):
            raise ValidationError({"key": "A plaintext HMAC secret is required for credential transfer."})
        try:
            key_bytes = APIKey.secret_to_bytes(secret)
        except ValueError as error:
            raise ValidationError({"key": "The HMAC secret has an invalid format."}) from error

        if new:
            instance.key = secret
            instance.purpose = row.get("purpose", APIKey.Purpose.FEEDBACK)
        else:
            if row.get("purpose", instance.purpose) != instance.purpose:
                raise ValidationError({"purpose": "The key ID has a different purpose on this site."})
            if not compare_digest(instance.key_bytes(), key_bytes):
                raise ValidationError({"identifier": "This key ID belongs to a different HMAC secret."})
