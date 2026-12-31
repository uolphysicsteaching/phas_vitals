from pathlib import Path

from django.db.migrations.loader import MigrationLoader
from django.db.migrations.writer import MigrationWriter
from django.test import override_settings

from phas_vitals.settings.common import MIGRATION_MODULES


@override_settings(MIGRATION_MODULES=MIGRATION_MODULES)
def test_sitetree_migrations_use_the_project_graph():
    loader = MigrationLoader(None)
    project_path = Path(__file__).resolve().parents[2] / "phas_vitals" / "sitetree_migrations"
    sitetree_migrations = {
        name: migration for (app, name), migration in loader.disk_migrations.items() if app == "sitetree"
    }

    assert set(sitetree_migrations) == {
        "0001_initial",
        "0002_alter_treeitem_parent_alter_treeitem_tree",
        "0003_alter_tree_title_alter_treeitem_title",
        "0004_phas_vitals_treeitem_tree",
    }
    assert all(Path(MigrationWriter(migration).basedir) == project_path for migration in sitetree_migrations.values())
    title_migration = sitetree_migrations["0003_alter_tree_title_alter_treeitem_title"]
    assert type(title_migration).__module__.startswith("phas_vitals.sitetree_migrations.")

    apps = loader.project_state().apps
    grouped_tree = apps.get_model("util", "GroupedTree")
    grouped_tree_item = apps.get_model("util", "GroupedTreeItem")
    tree_item = apps.get_model("sitetree", "TreeItem")

    assert apps.get_model("sitetree", "Tree")._meta.get_field("title").max_length == 256
    assert tree_item._meta.get_field("title").max_length == 256
    assert tree_item._meta.get_field("tree").related_model is grouped_tree
    assert grouped_tree_item._meta.get_field("tree").related_model is grouped_tree
    assert grouped_tree._meta.get_field("title").max_length == 256
    assert grouped_tree_item._meta.get_field("title").max_length == 256
