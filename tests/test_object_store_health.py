"""The object-store health probe must be S3-based, not a MinIO-only path.

MinIO's community edition was withdrawn upstream in 2026, so the platform now points
at any S3-compatible server. A path probe reports a working store as down (an
unknown path answers 403) and cannot tell a broken credential from a healthy one,
so the check has to make a real authenticated call.
"""

import asyncio
import inspect

from gds_api import health


def test_probe_no_longer_uses_the_minio_only_path():
    src = inspect.getsource(health)
    assert "/minio/health/live" not in src
    assert "_check_minio" not in src


def test_service_map_points_at_the_s3_probe():
    assert health.CHECKS["minio"] is health._check_object_store


def test_probe_authenticates_against_the_configured_bucket(monkeypatch):
    calls = {}

    class FakeMinio:
        def __init__(self, endpoint, access_key=None, secret_key=None, secure=None):
            calls["endpoint"] = endpoint
            calls["access_key"] = access_key
            calls["secure"] = secure

        def bucket_exists(self, bucket):
            calls["bucket"] = bucket
            return True

    import minio

    monkeypatch.setattr(minio, "Minio", FakeMinio)
    assert asyncio.run(health._check_object_store()) == "s3 api ok"
    assert calls["bucket"] == health.settings.minio_evidence_bucket
    assert calls["secure"] is False
    assert calls["endpoint"] == (
        f"{health.settings.minio_host}:{health.settings.minio_api_port}"
    )


def test_probe_reports_failure_when_credentials_are_rejected(monkeypatch):
    """A rejected credential must surface as unhealthy, not as a quiet pass."""

    class RejectingMinio:
        def __init__(self, *a, **kw):
            pass

        def bucket_exists(self, bucket):
            raise RuntimeError("AccessDenied")

    import minio

    monkeypatch.setattr(minio, "Minio", RejectingMinio)
    try:
        asyncio.run(health._check_object_store())
    except RuntimeError as exc:
        assert "AccessDenied" in str(exc)
    else:
        raise AssertionError("a rejected credential must not report healthy")
