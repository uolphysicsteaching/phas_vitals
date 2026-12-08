# Django imports
from django.db import migrations, models


def deduplicate_gradebook_columns(apps, schema_editor):
    """Consolidate legacy duplicate GradebookColumn records before constraining them."""
    GradebookColumn = apps.get_model("minerva", "GradebookColumn")
    database = schema_editor.connection.alias
    duplicate_keys = (
        GradebookColumn.objects.using(database)
        .values("module_id", "gradebook_id")
        .annotate(count=models.Count("pk"))
        .filter(count__gt=1)
    )
    for key in duplicate_keys.iterator():
        columns = list(
            GradebookColumn.objects.using(database)
            .filter(module_id=key["module_id"], gradebook_id=key["gradebook_id"])
            .order_by("pk")
        )
        retained_column = columns[0]
        update_fields = []
        for field_name in ("test_id", "category_id", "name"):
            if getattr(retained_column, field_name) is None:
                replacement = next(
                    (getattr(column, field_name) for column in columns[1:] if getattr(column, field_name) is not None),
                    None,
                )
                if replacement is not None:
                    setattr(retained_column, field_name, replacement)
                    update_fields.append(field_name)
        if update_fields:
            retained_column.save(update_fields=update_fields, using=database)
        GradebookColumn.objects.using(database).filter(pk__in=[column.pk for column in columns[1:]]).delete()


class Migration(migrations.Migration):

    # Commit duplicate cleanup before PostgreSQL adds the table constraint.
    atomic = False

    dependencies = [
        ("minerva", "0042_normalise_testcategory_order"),
    ]

    operations = [
        migrations.RunPython(deduplicate_gradebook_columns, migrations.RunPython.noop, atomic=True),
        migrations.AddConstraint(
            model_name="gradebookcolumn",
            constraint=models.UniqueConstraint(
                fields=("module", "gradebook_id"),
                name="gradebookcolumn_unique_module_gradebook_id",
            ),
        ),
    ]
