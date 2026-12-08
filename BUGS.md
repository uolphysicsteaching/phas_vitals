# Known Bugs and Issues

## Test settings cannot run Django checks with the production URL configuration

**File:** `phas_vitals/settings/test.py`

**Symptoms:**

Running `DJANGO_SETTINGS_MODULE=phas_vitals.settings.test python manage.py test ...` fails before
tests run with `LookupError: No installed app with label 'admin'`.

**Root cause:**

The test settings remove `django.contrib.admin`, while `phas_vitals.urls` always imports
`admin.site.urls`.

**Fix:**

Either include `django.contrib.admin` in the test applications or use a test-only URL configuration
that does not import the admin site.

## Invalid cohort integer conversion raises an unexpected TypeError

**Files:** `apps/accounts/models.py` (`Cohort.__int__`) and
`apps/accounts/tests.py` (`TestCohort.test_cohort_int_with_invalid_format`).

For a cohort with an invalid name, `Cohort.__int__` returns `None`. Python requires
`__int__` to return an integer, so `int(cohort)` raises `TypeError` rather than returning
`None` as the test expects. Reproduced with
`python -m pytest apps/accounts/tests.py::TestCohort::test_cohort_int_with_invalid_format`.
Define the intended invalid-name behaviour and update the method and test together;
raising `ValueError` would give callers an explicit conversion error.

## Pre-existing test failures in `TestVITALAdminActions`

**File:** `apps/vitals/tests.py` – class `TestVITALAdminActions`

**Symptoms:**

Several tests in `TestVITALAdminActions` fail or error when run with `--no-migrations`:

- `test_check_vital_creates_result_for_passing_student` – assertion fails (VITAL_Result not
  created with `passed=True`).
- `test_check_vital_required_fraction_sum_awards_vital` – assertion fails.
- Various tests that call `sample_module.students.add(sample_user)` – teardown
  `IntegrityError` because the default `ModuleEnrollment.status_id` value (`'RE'`) has no
  corresponding `StatusCode` row in the test database.

**Root causes:**

1. `Test_Score.save()` recalculates `passed` via `check_passed()`.  When no `Test_Attempt`
   records exist, `check_passed()` always returns `passed=False`, regardless of the value
   supplied to `get_or_create(defaults={'passed': True})`.  The tests create scores with
   `passed=True` in `defaults` but the custom `save()` resets the value to `False`.

2. `ModuleEnrollment` has `status = ForeignKey(StatusCode, default='RE')`.  The test
   database has no `StatusCode` rows, so Django's FK check raises `IntegrityError` during
   teardown when enrolled students are present.

**Fix:**

Apply the same workarounds used in `TestVITALCheckForQueryset`:

1. After creating a `Test_Score`, use `.update(passed=True)` to bypass the custom `save()`::

       score, _ = Test_Score.objects.get_or_create(test=..., user=..., defaults={"score": 80.0})
       Test_Score.objects.filter(pk=score.pk).update(passed=True)

2. Add the `sample_status_code` fixture (defined in `conftest.py`) as a parameter to every
   test method that calls `module.students.add(...)`.
