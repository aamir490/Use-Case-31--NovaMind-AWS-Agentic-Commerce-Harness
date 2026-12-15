"""Private-S3 frontend responder for the public API Gateway HTTP API."""
from __future__ import annotations

import base64
import mimetypes
import os
import re
from urllib.parse import unquote
from typing import Any

import boto3
from botocore.exceptions import ClientError

MAX_FILE_BYTES = 4 * 1024 * 1024
SPA_ROUTES = {"/", "/callback"}
IMMUTABLE_ASSET = re.compile(r"[.-][A-Za-z0-9_-]{8,}\.")
TEXT_TYPES = {"text/css", "text/html", "text/javascript", "application/javascript", "application/json", "application/xml", "image/svg+xml"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


def _response(status: int, body: str = "", *, headers: dict[str, str] | None = None, encoded: bool = False) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {**SECURITY_HEADERS, "Cache-Control": "no-store", **(headers or {})},
        "body": body,
        "isBase64Encoded": encoded,
    }


def _request_path(event: dict[str, Any]) -> tuple[str | None, str | None]:
    raw = event.get("rawPath") or event.get("path") or "/"
    if not isinstance(raw, str) or not raw.startswith("/"):
        return None, "Invalid request path"
    try:
        path = unquote(raw, errors="strict")
    except (UnicodeDecodeError, ValueError):
        return None, "Invalid request path"
    if "\x00" in path or "\\" in path or any(part in {".", ".."} for part in path.split("/")):
        return None, "Invalid request path"
    if len(path) > 2048 or path.startswith("//"):
        return None, "Invalid request path"
    return path, None


def _content_type(key: str) -> tuple[str, bool]:
    content_type = mimetypes.guess_type(key)[0] or "application/octet-stream"
    textual = content_type in TEXT_TYPES or content_type.startswith("text/")
    if textual and "charset=" not in content_type:
        content_type += "; charset=utf-8"
    return content_type, textual


def _cache_control(key: str) -> str:
    if key == "frontend/index.html":
        return "no-cache, no-store, must-revalidate"
    if key.startswith("frontend/assets/") and IMMUTABLE_ASSET.search(key):
        return "public, max-age=31536000, immutable"
    return "public, max-age=300"


def _get_object(client: Any, bucket: str, key: str) -> dict[str, Any] | None:
    try:
        return client.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in {"NoSuchKey", "NotFound", "404"}:
            return None
        if code != "AccessDenied":
            raise
        # S3 can return AccessDenied for an absent key when list permission is
        # unavailable in the request context. Verify absence with a prefix-only list.
        listed = client.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1)
        if not any(item.get("Key") == key for item in listed.get("Contents", [])):
            return None
        raise


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    request = event.get("requestContext", {}).get("http", {})
    method = str(request.get("method") or event.get("httpMethod") or "GET").upper()
    if method not in {"GET", "HEAD"}:
        return _response(405, "Method not allowed", headers={"Allow": "GET, HEAD", "Content-Type": "text/plain; charset=utf-8"})

    path, error = _request_path(event)
    if error:
        return _response(400, error, headers={"Content-Type": "text/plain; charset=utf-8"})
    assert path is not None
    key = "frontend/index.html" if path == "/" else "frontend/" + path.lstrip("/")
    bucket = os.environ.get("WEBSITE_BUCKET_NAME")
    if not bucket:
        return _response(500, "Frontend unavailable", headers={"Content-Type": "text/plain; charset=utf-8"})

    client = boto3.client("s3")
    try:
        obj = _get_object(client, bucket, key)
        if obj is None and path in SPA_ROUTES and key != "frontend/index.html":
            key = "frontend/index.html"
            obj = _get_object(client, bucket, key)
    except ClientError:
        return _response(500, "Frontend unavailable", headers={"Content-Type": "text/plain; charset=utf-8"})
    if obj is None:
        return _response(404, "Not found", headers={"Content-Type": "text/plain; charset=utf-8"})

    body = obj.get("Body")
    length = int(obj.get("ContentLength", 0))
    if length > MAX_FILE_BYTES:
        if body:
            body.close()
        return _response(413, "File exceeds response size limit", headers={"Content-Type": "text/plain; charset=utf-8"})

    content_type, textual = _content_type(key)
    headers = {
        "Content-Type": content_type,
        "Content-Length": str(length),
        "Cache-Control": _cache_control(key),
    }
    if method == "HEAD":
        if body:
            body.close()
        return _response(200, headers=headers)

    data = body.read(MAX_FILE_BYTES + 1) if body else b""
    if body:
        body.close()
    if len(data) > MAX_FILE_BYTES:
        return _response(413, "File exceeds response size limit", headers={"Content-Type": "text/plain; charset=utf-8"})
    if textual:
        try:
            return _response(200, data.decode("utf-8"), headers=headers)
        except UnicodeDecodeError:
            return _response(500, "Frontend unavailable", headers={"Content-Type": "text/plain; charset=utf-8"})
    return _response(200, base64.b64encode(data).decode("ascii"), headers=headers, encoded=True)
