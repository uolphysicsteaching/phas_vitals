"""Tests for util app security helpers."""

# Python imports
import hashlib
import hmac
import json
from unittest.mock import Mock, patch

# Django imports
from django.db import connection

# external imports
import pandas as pd
import pytest
from rest_framework.test import APIRequestFactory


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_adfs_backend_clears_non_finite_activity_scores(score):
    """Treat a non-finite derived activity score as unavailable during sign-in."""
    # app imports
    from util.backend import LeedsAdfsBaseBackend

    class User:
        """Minimal user object for derived-score normalisation."""

        activity_score = score
        pk = 1

    user = User()

    LeedsAdfsBaseBackend._normalise_activity_score(user)

    assert user.activity_score is None


@pytest.mark.parametrize("score", [0.0, 50.0, 100.0, None])
def test_adfs_backend_preserves_valid_activity_scores(score):
    """Preserve valid activity scores during sign-in."""
    # app imports
    from util.backend import LeedsAdfsBaseBackend

    class User:
        """Minimal user object for derived-score normalisation."""

        activity_score = score
        pk = 1

    user = User()

    LeedsAdfsBaseBackend._normalise_activity_score(user)

    assert user.activity_score == score


def test_adfs_backend_authenticates_user_after_clearing_non_finite_activity_score(monkeypatch):
    """Allow a valid callback to complete when its account has a stale non-finite score."""
    # app imports
    from util.backend import LeedsAdfsBaseBackend

    backend = LeedsAdfsBaseBackend()
    user = Mock(activity_score=float("inf"), pk=1)
    claims = {"tid": "adfs"}
    monkeypatch.setattr(backend, "validate_access_token", lambda access_token: claims)
    monkeypatch.setattr(backend, "process_user_groups", lambda claims, access_token: [])
    monkeypatch.setattr(backend, "create_user", lambda claims: user)
    monkeypatch.setattr(backend, "update_user_attributes", lambda user, claims: None)
    monkeypatch.setattr(backend, "update_user_groups", lambda user, groups: None)
    monkeypatch.setattr(backend, "update_user_flags", lambda user, claims, groups: None)

    with patch("util.backend.signals.post_authenticate.send"):
        result = backend.process_access_token("valid-access-token")

    assert result is user
    assert user.activity_score is None
    user.full_clean.assert_called_once_with()
    user.save.assert_called_once_with()


@pytest.mark.unit
def test_table_template_renders_orderable_column_link(rf):
    """Render an ordering link with the django-tables2 query-string tag."""
    # Django imports
    from django.template import Context, Engine

    # external imports
    import django_tables2 as tables

    class TestTable(tables.Table):
        """A minimal table with an orderable column."""

        name = tables.Column()

    request = rf.get("/minerva/test_view/")
    table = TestTable([{"name": "Ada Lovelace"}])

    engine = Engine(
        app_dirs=True,
        libraries={
            "django_htmx": "django_htmx.templatetags.django_htmx",
            "django_tables2": "django_tables2.templatetags.django_tables2",
            "i18n": "django.templatetags.i18n",
            "l10n": "django.templatetags.l10n",
            "util": "util.templatetags.util",
        },
    )
    content = engine.get_template("util/table.html").render(Context({"request": request, "table": table}))

    assert 'href="?sort=name"' in content


@pytest.mark.django_db
class TestGradebookImport:
    """Tests for the bulk Gradebook result importer."""

    def test_reads_plain_text_csv_and_skips_ragged_total_points_row(self, monkeypatch, tmp_path):
        """Accept a CSV detected as plain text and discard its shorter Total Points row."""
        # external imports
        from util import wizard

        gradebook = tmp_path / "gradebook.csv"
        gradebook.write_text(
            "Student ID,Email,Result\n" "Total Points,20\n" ",testuser@leeds.ac.uk,18\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(wizard, "get_mime", lambda filename: "text/plain")

        frame = wizard.GradebookImport._read_gradebook_file(gradebook)

        assert len(frame) == 1
        assert frame.iloc[0]["Email"] == "testuser@leeds.ac.uk"
        assert frame.iloc[0]["Result"] == 18
        columns = [(column, column) for column in frame.columns]
        assert wizard.GradebookImport()._guess_student_column(columns, frame) == ("Email", "Email")

    def test_blank_student_id_falls_back_to_email(self):
        """Use the email value when an individual row has no student number."""
        # external imports
        from util.wizard import GradebookImport

        frame = pd.DataFrame(
            {
                "Student ID": [123456, None],
                "Email": ["first@leeds.ac.uk", "second@leeds.ac.uk"],
            }
        )

        identifiers = GradebookImport._get_student_identifiers(frame, "Student ID")

        assert identifiers.tolist() == ["123456.0", "second@leeds.ac.uk"]

    def test_bulk_import_filters_students_and_recalculates_scores(self, sample_status_code, sample_user, sample_test):
        """Only enrolled students are imported and their best score is retained."""
        # external imports
        from minerva.models import ModuleEnrollment, Test_Attempt, Test_Score
        from util.wizard import GradebookImport

        ModuleEnrollment.objects.create(
            module=sample_test.module,
            student=sample_user,
            status=sample_status_code,
        )
        frame = pd.DataFrame(
            {
                "Result": [40.0, 75.0, 99.0],
                "Attempt date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            },
            index=[sample_user.number, sample_user.number, 999999],
        )

        result = GradebookImport._bulk_process_attempts(
            frame,
            sample_test.module,
            {"Result": sample_test},
            "Attempt date",
        )

        score = Test_Score.objects.get(user=sample_user, test=sample_test)
        assert result == {"rows": 3, "attempts": 2, "students": 1, "scores": 1}
        assert Test_Attempt.objects.filter(test_entry=score).count() == 2
        assert score.score == 75.0
        assert score.passed is True

    def test_bulk_import_matches_leeds_email_local_part_to_username(
        self, sample_status_code, sample_user, sample_test
    ):
        """Match an enrolled account by the username in its Leeds email address."""
        # external imports
        from minerva.models import ModuleEnrollment, Test_Attempt, Test_Score
        from util.wizard import GradebookImport

        ModuleEnrollment.objects.create(
            module=sample_test.module,
            student=sample_user,
            status=sample_status_code,
        )
        frame = pd.DataFrame({"Result": [17.0]}, index=[f"{sample_user.username}@leeds.ac.uk"])

        result = GradebookImport._bulk_process_attempts(
            frame,
            sample_test.module,
            {"Result": sample_test},
            None,
        )

        score = Test_Score.objects.get(user=sample_user, test=sample_test)
        assert result == {"rows": 1, "attempts": 1, "students": 1, "scores": 1}
        assert Test_Attempt.objects.get(test_entry=score).score == 17.0


@pytest.mark.django_db
@pytest.mark.unit
class TestAPIKeyStorage:
    """Test encrypted storage and HMAC compatibility for API keys."""

    def test_apikey_is_encrypted_at_rest(self):
        """Saving an API key should encrypt the stored database value."""
        # external imports
        from util.models import APIKey

        key = APIKey(key="a" * 128, comment="test key")
        key.save()
        key.refresh_from_db()

        assert key.key == "a" * 128
        assert key.identifier
        assert key.key_digest == hashlib.sha256(bytes.fromhex("a" * 128)).hexdigest()

        with connection.cursor() as cursor:
            cursor.execute("SELECT key FROM util_apikey WHERE id = %s", [key.pk])
            raw_key = cursor.fetchone()[0]
        assert raw_key.startswith("enc1:")
        assert raw_key != "a" * 128

    def test_hmac_auth_accepts_legacy_signature_format(self, sample_user):
        """Legacy HMAC headers without a key identifier should still authenticate."""
        # external imports
        from util.backend import HMACAuthentication
        from util.models import APIKey

        key = APIKey(key="b" * 128, comment="legacy key")
        key.save()
        payload = {"student": sample_user.username}
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        signature = hmac.new(key.key_bytes(), body, hashlib.sha256).hexdigest()
        request = APIRequestFactory().post(
            "/api/feedback/",
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"HMAC {signature}",
        )

        user, _ = HMACAuthentication().authenticate(request)

        assert user.pk == sample_user.pk
        assert getattr(user, "hmac_authenticated", False) is True

    def test_hmac_auth_accepts_identifier_prefixed_signature_format(self, sample_user):
        """Identifier-prefixed HMAC headers should look up a single API key."""
        # external imports
        from util.backend import HMACAuthentication
        from util.models import APIKey

        key = APIKey(key="c" * 128, comment="identified key")
        key.save()
        payload = {"student": sample_user.username}
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        signature = hmac.new(key.key_bytes(), body, hashlib.sha256).hexdigest()
        request = APIRequestFactory().post(
            "/api/feedback/",
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"HMAC {key.identifier}:{signature}",
        )

        user, _ = HMACAuthentication().authenticate(request)

        assert user.pk == sample_user.pk
        assert getattr(user, "hmac_authenticated", False) is True
