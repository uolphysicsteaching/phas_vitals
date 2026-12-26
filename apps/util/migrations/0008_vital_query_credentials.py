import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("minerva", "0043_gradebookcolumn_unique_module_gradebook_id"),
        ("util", "0007_widen_groupedtree_titles"),
    ]

    operations = [
        migrations.AddField(
            model_name="apikey",
            name="purpose",
            field=models.CharField(
                choices=[("feedback", "Gradescope feedback"), ("vital_query", "VITAL status query")],
                default="feedback",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="apikey",
            name="vital_query_modules",
            field=models.ManyToManyField(
                blank=True,
                help_text="Modules this VITAL query credential can read. An empty list grants no access.",
                related_name="+",
                to="minerva.module",
            ),
        ),
        migrations.CreateModel(
            name="VITALQueryNonce",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("nonce", models.CharField(max_length=32)),
                ("expires_at", models.DateTimeField(db_index=True)),
                (
                    "key",
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="util.apikey"),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("key", "nonce"), name="util_unique_vital_query_nonce"),
                ],
            },
        ),
    ]
