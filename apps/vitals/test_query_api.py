import hashlib
import hmac
import json
import secrets
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from minerva import models as minerva
from util.models import APIKey, VITALQueryNonce

from .models import VITAL, VITAL_Result, VITAL_Test_Map
from .query_api import QUERY_PATH, request_signature

pytestmark = pytest.mark.django_db


@pytest.fixture
def query_key(sample_module, sample_user, sample_status_code):
    credential = APIKey.new(purpose=APIKey.Purpose.VITAL_QUERY)
    credential.vital_query_modules.add(sample_module)
    minerva.ModuleEnrollment.objects.create(module=sample_module, student=sample_user, status=sample_status_code)
    return credential


@pytest.fixture
def query(sample_module, sample_user):
    return {
        "student_number": sample_user.number,
        "module_code": sample_module.code,
        "exam_code": sample_module.exam_code,
    }


def signed_post(client, credential, payload, *, timestamp=None, nonce=None, replacement_body=None):
    body = json.dumps(payload).encode()
    timestamp = str(int(timezone.now().timestamp()) if timestamp is None else timestamp)
    nonce = nonce or secrets.token_hex(16)
    signature = request_signature(credential.key_bytes(), credential.identifier, timestamp, nonce, body)
    response = client.post(
        reverse("vital-status"),
        body if replacement_body is None else replacement_body,
        content_type="application/json",
        secure=True,
        headers={
            "Authorization": f"PHAS-HMAC-V1 {credential.identifier}:{signature}",
            "X-PHAS-Timestamp": timestamp,
            "X-PHAS-Nonce": nonce,
        },
    )
    if "X-PHAS-Signature" in response:
        digest = hashlib.sha256(response.content).hexdigest()
        message = f"phas-vital-status-v1-response\n{signature}\n{response.status_code}\n{digest}"
        assert response["X-PHAS-Signature"] == hmac.digest(credential.key_bytes(), message.encode(), "sha256").hex()
    assert "no-store" in response["Cache-Control"]
    return response


def test_returns_only_recorded_outcomes_and_pending(client, query_key, query, sample_module, sample_user, sample_test):
    passed = VITAL.objects.create(module=sample_module, VITAL_ID="A", name="Manual award")
    failed = VITAL.objects.create(module=sample_module, VITAL_ID="B", name="Recorded fail")
    pending = VITAL.objects.create(module=sample_module, VITAL_ID="C", name="Pending")
    VITAL.objects.create(module=sample_module, VITAL_ID="D", name="Unattempted")
    VITAL.objects.create(module=sample_module, name="No ID")
    future = VITAL.objects.create(module=sample_module, VITAL_ID="E", name="Future")
    future_test = minerva.Test.objects.create(
        module=sample_module, test_id="future", name="Future test", release_date=timezone.now() + timedelta(days=1)
    )
    VITAL_Test_Map.objects.create(vital=future, test=future_test)
    VITAL_Test_Map.objects.create(vital=pending, test=sample_test)
    VITAL_Result.objects.create(vital=passed, user=sample_user, passed=True, locked=True)
    VITAL_Result.objects.create(vital=failed, user=sample_user, passed=False)
    minerva.Test_Score.objects.bulk_create([minerva.Test_Score(user=sample_user, test=sample_test)])

    response = signed_post(client, query_key, query)

    assert response.status_code == 200
    assert "X-PHAS-Signature" in response
    assert response.json() == {"results": {"A": True, "B": False, "D": None}, "pending": ["C"]}
    assert VITAL_Result.objects.filter(user=sample_user).count() == 2


def test_test_filters_must_match_same_linked_test(client, query_key, query, sample_module, sample_user):
    lab = minerva.TestCategory.objects.create(module=sample_module, text="Laboratory", category_id="lab")
    coding = minerva.TestCategory.objects.create(module=sample_module, text="Programming", category_id="coding")
    matching = minerva.Test.objects.create(
        module=sample_module, test_id="exercise-one", name="Exercise One", category=coding
    )
    other = minerva.Test.objects.create(module=sample_module, test_id="exercise-two", name="Exercise Two", category=lab)
    category_only = minerva.Test.objects.create(module=sample_module, test_id="quiz", name="Quiz", category=coding)
    selected = VITAL.objects.create(module=sample_module, VITAL_ID="A", name="Coding outcome")
    excluded = VITAL.objects.create(module=sample_module, VITAL_ID="B", name="Coding practice")
    VITAL_Test_Map.objects.create(vital=selected, test=matching)
    VITAL_Test_Map.objects.create(vital=excluded, test=other)
    VITAL_Test_Map.objects.create(vital=excluded, test=category_only)
    VITAL_Result.objects.create(vital=selected, user=sample_user, passed=True)

    response = signed_post(
        client, query_key, {**query, "vital_name": "coding*", "test_name": "EXERCISE*", "test_category": "Programming"}
    )

    assert response.status_code == 200
    assert response.json() == {"results": {"A": True}, "pending": []}


def test_enrollment_module_scope_and_query_validation(client, query_key, query, sample_module):
    absent = signed_post(client, query_key, {**query, "student_number": 42})
    variant = signed_post(client, query_key, {**query, "exam_code": 2})
    query_key.vital_query_modules.remove(sample_module)
    denied = signed_post(client, query_key, query)
    assert [response.status_code for response in (absent, variant, denied)] == [404, 404, 404]
    assert absent.json() == variant.json() == denied.json()
    assert signed_post(client, query_key, {**query, "vital_name": "a*b"}).status_code == 400
    assert signed_post(client, query_key, {**query, "unexpected": "field"}).status_code == 400


def test_replay_stale_tampered_and_feedback_credentials_rejected(client, query_key, query, sample_user):
    nonce = "1" * 32
    assert signed_post(client, query_key, query, nonce=nonce).status_code == 200
    assert signed_post(client, query_key, query, nonce=nonce).status_code == 409
    assert signed_post(client, query_key, query, timestamp=1).status_code == 401
    assert signed_post(client, query_key, query, replacement_body=b"{}").status_code == 401
    assert signed_post(client, APIKey.new(), query).status_code == 401
    assert VITALQueryNonce.objects.filter(key=query_key).count() == 1
    query_key.is_active = False
    query_key.save(update_fields=("is_active",))
    assert signed_post(client, query_key, query).status_code == 401
    query_key.is_active = True
    query_key.save(update_fields=("is_active",))
    feedback = json.dumps({"student": sample_user.username}).encode()
    mac = hmac.digest(query_key.key_bytes(), feedback, "sha256").hex()
    for authorization in (f"HMAC {mac}", f"HMAC {query_key.identifier}:{mac}"):
        response = client.post(
            "/api/feedback/", feedback, content_type="application/json", headers={"Authorization": authorization}
        )
        assert response.status_code in (401, 403)


def test_query_is_https_post_at_the_signed_path(client, query_key, query):
    assert reverse("vital-status") == QUERY_PATH
    assert client.get(QUERY_PATH, secure=True).status_code == 405
    assert client.post(QUERY_PATH, query, content_type="application/json").status_code == 400
