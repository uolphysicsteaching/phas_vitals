VITAL status API
================

A server-side client can query the recorded outcomes for one student and module
with an HTTPS POST to ``/api/v1/vital-status/``. In the API key admin, add a
credential with purpose **VITAL status query** and choose the modules it can
read. An empty module list grants no access. Generate a fresh HMAC secret of at
least 32 random bytes. For example, ``APIKey.new(purpose=APIKey.Purpose.VITAL_QUERY)``
generates a key with 64 random bytes. The existing credential transfer resource
copies the secret, identifier and purpose between sites. Assign module access
locally in VITALs. Query credentials are separate from Gradescope feedback
credentials.

In ``phas_coding``, set ``PHAS_VITALS_QUERY_KEY_ID`` to the imported credential's
identifier. ``PHAS_VITALS_URL`` can override the default HTTPS VITALs origin. Use
the institutional number and module resolved from the authenticated user or
trusted grading context.

For an Azure private route, set ``PHAS_VITALS_CONNECT_HOST`` to the private
IPv4 address or DNS name and ``PHAS_VITALS_CONNECT_PORT`` to the internal HTTPS
port (443 by default). Keep ``PHAS_VITALS_URL`` set to the certificate's public
HTTPS origin, normally ``https://phas-vitals.leeds.ac.uk``. The private address
and port select the TCP destination. The public origin supplies the HTTP Host,
TLS SNI and certificate hostname. The private connection goes directly to
that address and uses the usual CA bundle, or the one set in
``REQUESTS_CA_BUNDLE``.

.. code-block:: python

   from phys_utils.vital_status_client import query_vital_status

   report = query_vital_status(
       student.number, "PHAS1234", 1,
       vital_name="Programming*", test_category="Code Tasks",
   )
   statuses = report.results
   pending = report.pending

Query and response
------------------

The request body is a JSON object with ``student_number``, ``module_code``, and
``exam_code``. Optional ``vital_name``, ``test_name``, and ``test_category``
match names case-insensitively. Use a final ``*`` for a prefix match.
The test and category filters must match the same linked test. These filters
select VITALs. The returned outcomes apply to the VITAL as a whole.

.. code-block:: json

   {"results": {"VITAL-A": true, "VITAL-B": false, "VITAL-C": null}, "pending": ["VITAL-D"]}

``true`` and ``false`` are recorded outcomes, including manual awards.
``null`` denotes a VITAL without a recorded result or linked test score.
An attempted VITAL awaiting a recorded outcome appears in ``pending``.
VITALs without a public ID and those with an explicit future release date are
excluded. An empty successful match returns empty ``results`` and ``pending``.
An inaccessible module or invalid enrolment returns HTTP 404.

Signing
-------

The client sends ``Authorization: PHAS-HMAC-V1 key-id:hex-mac``,
``X-PHAS-Timestamp`` (Unix seconds), and ``X-PHAS-Nonce`` (32 lowercase hex
characters). The HMAC-SHA256 input is the ASCII sequence of these values
joined by one LF, without a final LF:

1. ``phas-vital-status-v1-request``
2. ``POST``
3. ``/api/v1/vital-status/``
4. Key ID
5. Timestamp
6. Nonce
7. Lowercase hex SHA-256 digest of the exact body bytes

The API checks freshness and claims the nonce in its database before using the
query. Responses to authenticated requests carry ``X-PHAS-Signature``.
The HMAC input is ``phas-vital-status-v1-response``, the request MAC, the decimal
HTTP status, and the lowercase hex SHA-256 digest of the response body, joined
by LF without a final LF. The client verifies this signature before using
the response. Authentication failures can be unsigned and are treated as
errors by the client.
