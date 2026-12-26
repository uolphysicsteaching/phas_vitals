"""Read-only, service-authenticated access to recorded VITAL outcomes."""

import hashlib
import hmac
import json
import re
from datetime import timedelta

from django.core.exceptions import RequestDataTooBig
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import serializers

from minerva.models import Module, ModuleEnrollment, Test_Score
from util.models import APIKey, VITALQueryNonce

from .models import VITAL, VITAL_Result, VITAL_Test_Map

QUERY_PATH = "/api/v1/vital-status/"
MAX_REQUEST_AGE = 300
MAX_FUTURE_SKEW = 30
MAX_BODY_BYTES = 8192

AUTHORIZATION = re.compile(r"PHAS-HMAC-V1 ([A-Za-z0-9_.-]{1,32}):([0-9a-f]{64})")
TIMESTAMP = re.compile(r"[0-9]{1,12}")
NONCE = re.compile(r"[0-9a-f]{32}")


def request_signature(key, key_id, timestamp, nonce, body):
    content_digest = hashlib.sha256(body).hexdigest()
    message = f"phas-vital-status-v1-request\nPOST\n{QUERY_PATH}\n{key_id}\n{timestamp}\n{nonce}\n{content_digest}"
    return hmac.digest(key, message.encode("ascii"), "sha256").hex()


def signed_response(key, request_mac, data, *, status=200):
    response = JsonResponse(data, status=status)
    content_digest = hashlib.sha256(response.content).hexdigest()
    message = f"phas-vital-status-v1-response\n{request_mac}\n{status}\n{content_digest}"
    response.headers["X-PHAS-Signature"] = hmac.digest(key, message.encode("ascii"), "sha256").hex()
    return response


class NameFilter(serializers.CharField):
    """Case-insensitive exact match, or prefix match with a final asterisk."""

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if value == "*" or "*" in value[:-1]:
            raise serializers.ValidationError("Use an exact name or a nonempty prefix followed by '*'.")
        return value


class VITALStatusQuery(serializers.Serializer):
    student_number = serializers.IntegerField(min_value=1, max_value=2147483647)
    module_code = serializers.CharField(max_length=11)
    exam_code = serializers.ChoiceField(choices=Module.EXAM_CODES)
    vital_name = NameFilter(max_length=256, required=False)
    test_name = NameFilter(max_length=256, required=False)
    test_category = NameFilter(max_length=81, required=False)


def name_filter(field, expression):
    if expression.endswith("*"):
        return {f"{field}__istartswith": expression[:-1]}
    return {f"{field}__iexact": expression}


def query_status(enrollment, query, now):
    vitals = (
        VITAL.objects.filter(module_id=enrollment.module_id)
        .filter(Q(release__isnull=True) | Q(release__lte=now))
        .exclude(Q(VITAL_ID__isnull=True) | Q(VITAL_ID=""))
    )
    if vital_name := query.get("vital_name"):
        vitals = vitals.filter(**name_filter("name", vital_name))

    if query.get("test_name") or query.get("test_category"):
        linked_tests = VITAL_Test_Map.objects.filter(vital_id=OuterRef("pk"))
        if test_name := query.get("test_name"):
            linked_tests = linked_tests.filter(**name_filter("test__name", test_name))
        if category := query.get("test_category"):
            linked_tests = linked_tests.filter(**name_filter("test__category__text", category))
        vitals = vitals.filter(Exists(linked_tests))

    results = VITAL_Result.objects.filter(vital_id=OuterRef("pk"), user_id=enrollment.student_id)
    attempts = Test_Score.objects.filter(test__vitals_mappings__vital_id=OuterRef("pk"), user_id=enrollment.student_id)
    statuses = vitals.annotate(
        recorded_pass=Subquery(results.order_by().values("passed")[:1]),
        has_attempt=Exists(attempts),
    ).order_by("VITAL_ID").values_list("VITAL_ID", "recorded_pass", "has_attempt")

    recorded = {}
    pending = []
    for vital_id, passed, attempted in statuses:
        if passed is None and attempted:
            pending.append(vital_id)
        else:
            recorded[vital_id] = passed
    return {"results": recorded, "pending": pending}


@csrf_exempt
@never_cache
@require_POST
def vital_status(request):
    if not request.is_secure():
        return JsonResponse({"error": "https_required"}, status=400)
    if request.path != QUERY_PATH or request.META.get("QUERY_STRING"):
        return JsonResponse({"error": "invalid_target"}, status=400)

    auth = AUTHORIZATION.fullmatch(request.headers.get("Authorization", ""))
    timestamp = request.headers.get("X-PHAS-Timestamp", "")
    nonce = request.headers.get("X-PHAS-Nonce", "")
    now = timezone.now()
    if (
        not auth
        or not TIMESTAMP.fullmatch(timestamp)
        or not NONCE.fullmatch(nonce)
        or not -MAX_FUTURE_SKEW <= now.timestamp() - int(timestamp) <= MAX_REQUEST_AGE
    ):
        return JsonResponse({"error": "invalid_authentication"}, status=401)
    try:
        body = request.body
    except RequestDataTooBig:
        return JsonResponse({"error": "body_too_large"}, status=413)
    if len(body) > MAX_BODY_BYTES:
        return JsonResponse({"error": "body_too_large"}, status=413)

    key_id, provided_mac = auth.groups()
    credential = APIKey.objects.filter(identifier=key_id, purpose=APIKey.Purpose.VITAL_QUERY, is_active=True).first()
    if credential is None:
        return JsonResponse({"error": "invalid_authentication"}, status=401)
    try:
        key = credential.key_bytes()
    except (TypeError, ValueError):
        key = b""
    if not key or len(key) < 32 or not hmac.compare_digest(
        request_signature(key, key_id, timestamp, nonce, body), provided_mac
    ):
        return JsonResponse({"error": "invalid_authentication"}, status=401)

    # Expire a nonce only after a request signed with its timestamp can no longer be accepted.
    VITALQueryNonce.objects.filter(expires_at__lt=now).delete()
    expires_at = now + timedelta(seconds=MAX_REQUEST_AGE + MAX_FUTURE_SKEW)
    _, claimed = VITALQueryNonce.objects.get_or_create(key=credential, nonce=nonce, defaults={"expires_at": expires_at})
    if not claimed:
        return signed_response(key, provided_mac, {"error": "replayed_request"}, status=409)

    if request.content_type != "application/json":
        return signed_response(key, provided_mac, {"error": "unsupported_media_type"}, status=415)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return signed_response(key, provided_mac, {"error": "invalid_json"}, status=400)
    serializer = VITALStatusQuery(data=payload)
    if not isinstance(payload, dict) or payload.keys() - serializer.fields.keys() or not serializer.is_valid():
        return signed_response(
            key, provided_mac, {"error": "invalid_query", "fields": list(serializer.fields)}, status=400
        )

    query = serializer.validated_data
    enrollment = ModuleEnrollment.objects.filter(
        module__in=credential.vital_query_modules.all(),
        module__code=query["module_code"],
        module__exam_code=query["exam_code"],
        student__number=query["student_number"],
        student__is_active=True,
        status__valid=True,
    ).first()
    if enrollment is None:
        return signed_response(key, provided_mac, {"error": "no_accessible_enrollment"}, status=404)
    return signed_response(key, provided_mac, query_status(enrollment, query, now))
