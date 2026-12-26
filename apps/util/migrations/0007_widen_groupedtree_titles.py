"""Match the title lengths inherited from django-sitetree 1.20."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("util", "0006_apikey_identifier_digest_encryption"),
    ]

    operations = [
        migrations.AlterField(
            model_name="groupedtree",
            name="title",
            field=models.CharField(
                blank=True,
                help_text="Site tree title for presentational purposes.",
                max_length=256,
                verbose_name="Title",
            ),
        ),
        migrations.AlterField(
            model_name="groupedtreeitem",
            name="title",
            field=models.CharField(
                help_text="Site tree item title. Can contain template variables E.g.: {{ mytitle }}.",
                max_length=256,
                verbose_name="Title",
            ),
        ),
    ]
