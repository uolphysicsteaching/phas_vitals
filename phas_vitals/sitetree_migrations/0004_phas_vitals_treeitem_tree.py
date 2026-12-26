"""Align the built-in TreeItem foreign key with the configured tree model."""

from django.db import migrations, models


def check_tree_target(apps, schema_editor, target_app, target_model):
    tree_items = apps.get_model("sitetree", "TreeItem")
    target = apps.get_model(target_app, target_model)
    table = tree_items._meta.db_table
    column = tree_items._meta.get_field("tree").column
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            # Keep other connections from inserting legacy links before the FK changes.
            cursor.execute(f"LOCK TABLE {schema_editor.quote_name(table)} IN SHARE ROW EXCLUSIVE MODE")
        if not tree_items._base_manager.using(connection.alias).exists():
            return
        constraints = connection.introspection.get_constraints(cursor, table)

    foreign_keys = {
        constraint["foreign_key"]
        for constraint in constraints.values()
        if constraint["columns"] == [column] and constraint["foreign_key"]
    }
    if foreign_keys != {(target._meta.db_table, target._meta.pk.column)}:
        raise RuntimeError(
            f"Cannot change {table}.{column} to point to {target._meta.db_table} while existing rows "
            "use a different or unknown tree relationship. Review and migrate the built-in SiteTree rows "
            "explicitly before retrying."
        )


def check_forward(apps, schema_editor):
    check_tree_target(apps, schema_editor, "util", "GroupedTree")


def check_reverse(apps, schema_editor):
    check_tree_target(apps, schema_editor, "sitetree", "Tree")


class Migration(migrations.Migration):
    dependencies = [
        ("sitetree", "0003_alter_tree_title_alter_treeitem_title"),
        ("util", "0004_groupedtree_alter_groupedtreeitem_groups_and_more"),
    ]

    operations = [
        migrations.RunPython(check_forward, migrations.RunPython.noop, hints={"model_name": "treeitem"}),
        migrations.AlterField(
            model_name="treeitem",
            name="tree",
            field=models.ForeignKey(
                "util.groupedtree",
                on_delete=models.CASCADE,
                related_name="%(class)s_tree",
                verbose_name="Site Tree",
                help_text="Site tree this item belongs to.",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, check_reverse, hints={"model_name": "treeitem"}),
    ]
