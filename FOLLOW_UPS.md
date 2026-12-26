# phas_vitals follow-ups

## Academic integrity imports

- [ ] Retire `AcademicIntegrityUpload` and the `/tutorial/admin/ai_upload/` route. The old view reads `Pass Date` and assigns `TutorialAssignment.integrity_test`, a field removed by tutorial migration `0003`. Use the gradebook CSV wizard at `/util/gradebook/` to import results for the configured academic integrity test. [Wizard implementation](apps/util/wizard.py)
- [ ] Verify the current academic integrity export against the wizard with a representative CSV. The wizard maps a numeric mark column to a Minerva test. If the export contains only pass dates, document how to produce a mark column before changing the dashboard link.
- [ ] Update the tutorial admin dashboard link, remove the obsolete upload template and view export, and update the route and view references in [the project structure guide](doc/source/structure.rst). Check for bookmarks and links stored in the deployed site tree before removing the route. Review the remaining `AIT` toggle in [the tutorial group views](apps/tutorial/views/groups.py) for the same retired field.

## Django 6.2 rollout

The initial recheck passed all 261 tests and 33 subtests on Django 5.2.19 and the [6.2 development snapshot at bb4be85](https://github.com/django/django/commit/bb4be85f88aa6535bcebf2cf2f7ea5661d8b45b5) using Python 3.13 and the local Conda test environment. Both versions applied the then-current migrations to fresh PostgreSQL 18 databases using production settings with synthetic credentials. These checks used fresh schemas with no production data.

The snapshot completed `collectstatic` with 15 duplicate-path skips. The 5.2 dry run also reported 15 conflicts under `admin/`. Verify the intended admin styles and icons in the browser during staging.

- [ ] Inventory the RHEL 8.10 server's `django` Conda environment and record a reproducible production specification. The checkout currently provides a [Django 5.2 test environment](environment-test.yaml). Verify the database driver, Python 3.12 or newer, and `asgiref` 3.14 or newer against the target Django release.
- [ ] Upgrade PostgreSQL 15 to 16 or newer in staging. Run migrations against an empty database and a sanitized copy of the deployed database. Include the deployed SiteTree migration history in the check.
- [x] Resolve SiteTree and `util` migration drift. The project now owns SiteTree's migration path, retains the existing upstream migration names, widens the custom title fields, and adds a migration for the built-in `TreeItem.tree` foreign key. Fresh migrations, the menu fixture, and `makemigrations sitetree util --check --dry-run` passed on both versions. A simulated upgrade preserved the custom menu and an extra SiteTree migration record. The full suite passed 262 tests and 33 subtests on both versions.
- [ ] Check the deployed SiteTree foreign key and legacy menu rows before applying the new migrations. If built-in `sitetree_treeitem` rows point to `sitetree_tree`, the migration stops to prevent their reassignment by numeric ID. Review the mapping on a sanitized database copy while preserving the existing migration records. [SiteTree settings](doc/source/settings.rst)
- [ ] Recheck the Django bounds on `django-celery-beat` and `django-timezone-field`. The versions reviewed, 2.9.0 and 7.2.2, respectively require Django below 6.1 and below 6.2. Verify a clean dependency solve for the release candidate and final release.
- [ ] Exercise the site-specific integrations in staging. Cover HTMX pagination and forms, DAL admin filters and chained choices, Baton admin pages, ADFS login, OAuth token flows, and a real Celery beat-to-worker run that batches tasks and stores their results.
- [ ] Review the production deployment check warnings against the actual OAuth clients and hosting configuration. Both Django versions reported the same eight OAuth Toolkit warnings and one HSTS preload warning.
- [ ] Rerun the test suite and template checks on the Django 6.2 release candidate and final release. Both tested versions compiled 79 of 86 tracked templates. Review the seven existing tutorial template errors, including legacy `buttons` tags and the unclosed block in [the marksheets template](apps/tutorial/templates/tutorial/marksheets.html).

## Later compatibility cleanup

- [ ] Migrate the SMTP configuration to `MAILERS` and convert `ADMINS` and `MANAGERS` to address strings ahead of Django 2028. Use the staged configuration to verify both ordinary mail and admin notifications. [Django deprecation timeline](https://docs.djangoproject.com/en/dev/internals/deprecation/)
- [ ] Replace the tutorial model's Django `cached_property` import with `functools.cached_property`. Check installed package warnings again when updating `django-htmx`, `django-tables2`, `django-import-export`, Django REST framework, and `django-admin-sortable2`.
- [ ] Replace `np.NaN` where it remains in the tutorial engagement and spreadsheet paths. Exercise those branches with the NumPy version selected for deployment.
