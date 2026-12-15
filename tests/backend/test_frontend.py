import base64
import io
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from commerce import frontend


class FakeS3:
    def __init__(self, objects):
        self.objects = objects
        self.keys = []

    def get_object(self, *, Bucket, Key):
        self.keys.append((Bucket, Key))
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        value = self.objects[Key]
        return {"ContentLength": len(value), "Body": io.BytesIO(value)}

    def list_objects_v2(self, *, Bucket, Prefix, MaxKeys):
        return {"Contents": [{"Key": key} for key in self.objects if key.startswith(Prefix)][:MaxKeys]}


@pytest.fixture
def fake_s3(monkeypatch):
    client = FakeS3({
        "frontend/index.html": b"<!doctype html><title>NovaMind</title>",
        "frontend/assets/app-12345678.js": b"export default true",
        "frontend/assets/logo.png": b"\x89PNG\r\n\x1a\n\x00binary",
    })
    monkeypatch.setenv("WEBSITE_BUCKET_NAME", "private-site-bucket")
    monkeypatch.setattr(frontend.boto3, "client", lambda service: client)
    return client


def test_static_text_and_content_type(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/assets/app-12345678.js", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 200
    assert result["body"] == "export default true"
    assert result["headers"]["Content-Type"].startswith(("text/javascript", "application/javascript"))
    assert result["headers"]["X-Content-Type-Options"] == "nosniff"


def test_binary_response_is_base64_encoded(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/assets/logo.png", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 200
    assert result["isBase64Encoded"] is True
    assert base64.b64decode(result["body"]) == b"\x89PNG\r\n\x1a\n\x00binary"


def test_root_and_callback_use_index_document(fake_s3):
    for path in ("/", "/callback"):
        result = frontend.lambda_handler({"rawPath": path, "requestContext": {"http": {"method": "GET"}}}, None)
        assert result["statusCode"] == 200
        assert result["body"].startswith("<!doctype html>")
    assert fake_s3.keys[-1] == ("private-site-bucket", "frontend/index.html")


def test_missing_static_asset_returns_404_without_spa_fallback(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/assets/missing.js", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 404
    assert result["body"] == "Not found"


def test_s3_access_denied_for_missing_key_is_disambiguated_by_scoped_list(fake_s3):
    original = fake_s3.get_object
    def get_object(*, Bucket, Key):
        if Key == "frontend/assets/missing.js":
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
        return original(Bucket=Bucket, Key=Key)
    fake_s3.get_object = get_object
    result = frontend.lambda_handler({"rawPath": "/assets/missing.js", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 404


def test_path_traversal_is_rejected_before_s3(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/%2e%2e/secrets.json", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 400
    assert fake_s3.keys == []


def test_cache_headers_distinguish_index_and_hashed_assets(fake_s3):
    index = frontend.lambda_handler({"rawPath": "/", "requestContext": {"http": {"method": "GET"}}}, None)
    asset = frontend.lambda_handler({"rawPath": "/assets/app-12345678.js", "requestContext": {"http": {"method": "GET"}}}, None)
    assert index["headers"]["Cache-Control"] == "no-cache, no-store, must-revalidate"
    assert asset["headers"]["Cache-Control"] == "public, max-age=31536000, immutable"


def test_head_returns_metadata_without_body(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/assets/logo.png", "requestContext": {"http": {"method": "HEAD"}}}, None)
    assert result["statusCode"] == 200
    assert result["body"] == ""
    assert result["headers"]["Content-Length"] == str(len(b"\x89PNG\r\n\x1a\n\x00binary"))


def test_buffered_response_size_limit(fake_s3):
    class Large:
        def read(self, size=-1):
            raise AssertionError("oversized response must not be buffered")
        def close(self):
            pass

    fake_s3.objects["frontend/large.bin"] = b""
    fake_s3.get_object = lambda **kwargs: {"ContentLength": frontend.MAX_FILE_BYTES + 1, "Body": Large()}
    result = frontend.lambda_handler({"rawPath": "/large.bin", "requestContext": {"http": {"method": "GET"}}}, None)
    assert result["statusCode"] == 413


def test_non_get_methods_are_not_served(fake_s3):
    result = frontend.lambda_handler({"rawPath": "/", "requestContext": {"http": {"method": "POST"}}}, None)
    assert result["statusCode"] == 405
    assert result["headers"]["Allow"] == "GET, HEAD"
    assert fake_s3.keys == []
