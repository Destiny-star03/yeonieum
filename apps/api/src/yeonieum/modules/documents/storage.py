"""Opaque immutable files outside web assets. Content checks are not malware scanning."""

import hashlib
import re
import zipfile
from base64 import b64encode
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

# API Gateway caps a request or response at 10 MB, so bigger files go to and from S3 directly.
DIRECT_DOWNLOAD_BYTES = 8 * 1024 * 1024
DIRECT_UPLOAD_SECONDS = 300

EXTENSIONS = {".pdf", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".docx", ".xlsx", ".pptx", ".hwpx", ".hwp"}


def valid_filename(value):
    if (
        Path(value).suffix.lower() not in EXTENSIONS
        or any(c in value for c in "/\\\r\n\x00:")
        or any(ord(c) < 32 for c in value)
        or value in {".", ".."}
    ):
        raise HTTPException(422, "지원하는 파일 이름·형식을 확인해 주세요.")
    return value


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def validate_content(path, filename, *, max_unpacked=100 * 1024 * 1024):
    suffix = Path(filename).suffix.lower()
    with path.open("rb") as source:
        head = source.read(16)
    signatures = {
        ".pdf": b"%PDF-",
        ".png": b"\x89PNG\r\n\x1a\n",
        ".jpg": b"\xff\xd8\xff",
        ".jpeg": b"\xff\xd8\xff",
        ".hwp": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    }
    try:
        if suffix in signatures:
            if not head.startswith(signatures[suffix]):
                raise ValueError()
        elif suffix in {".txt", ".csv"}:
            with path.open("r", encoding="utf-8-sig") as source:
                while chunk := source.read(65536):
                    if "\x00" in chunk:
                        raise ValueError()
        else:
            required = {
                ".docx": "word/document.xml",
                ".xlsx": "xl/workbook.xml",
                ".pptx": "ppt/presentation.xml",
                ".hwpx": "Contents/content.hpf",
            }[suffix]
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if (
                    len(entries) > 10000
                    or sum(i.file_size for i in entries) > max_unpacked
                    or any(i.flag_bits & 1 for i in entries)
                    or required not in archive.namelist()
                    or any("vbaproject" in i.filename.lower() for i in entries)
                ):
                    raise ValueError()
    except (ValueError, UnicodeError, zipfile.BadZipFile, KeyError):
        raise HTTPException(422, "파일 내용과 형식이 맞지 않거나 지원하지 않는 파일입니다.") from None


class FileStore:
    def __init__(self, root, client=None, bucket=None, prefix=None):
        self.root = Path(root)
        self.client, self.bucket, self.prefix = client, bucket, prefix

    def path(self, key):
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            raise HTTPException(409, "파일 저장 정보가 올바르지 않습니다.")
        return self.root / key

    def publish(self, key, digest):
        if self.client is None:
            return
        try:
            with self.path(key).open("rb") as source:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=f"{self.prefix}/{key}",
                    Body=source,
                    ChecksumSHA256=b64encode(bytes.fromhex(digest)).decode("ascii"),
                    IfNoneMatch="*",
                )
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "파일 저장소에 연결하지 못했습니다. 다시 시도해 주세요.") from error

    @staticmethod
    def verify(path, version):
        if (
            not path.is_file()
            or path.stat().st_size != version["size"]
            or checksum(path) != version["checksum"]
        ):
            raise HTTPException(409, "파일이 없거나 무결성 확인에 실패했습니다. 백업을 확인해 주세요.")

    @contextmanager
    def verified(self, version):
        path = self.path(version["storage_key"])
        if self.client is None:
            self.verify(path, version)
            yield path
            return
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.root) as temporary:
            download = Path(temporary) / path.name
            try:
                result = self.client.get_object(Bucket=self.bucket, Key=f"{self.prefix}/{path.name}")
                with closing(result["Body"]) as body:
                    if result["ContentLength"] != version["size"]:
                        raise HTTPException(409, "저장된 파일 크기가 기록과 일치하지 않습니다.")
                    with download.open("xb") as output:
                        for chunk in body.iter_chunks(chunk_size=256 * 1024):
                            output.write(chunk)
            except (BotoCoreError, ClientError) as error:
                raise HTTPException(503, "파일을 저장소에서 읽지 못했습니다. 다시 시도해 주세요.") from error
            self.verify(download, version)
            yield download

    # ---- direct transfers (S3 mode only) ----
    @staticmethod
    def staging_key(upload_id):
        if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise HTTPException(404, "업로드 요청을 찾을 수 없습니다.")
        return f"staging/{upload_id}"

    def direct_upload(self, upload_id, size):
        """A presigned POST that accepts exactly this many bytes at staging/<upload_id>, or None locally."""
        if self.client is None:
            return None
        try:
            post = self.client.generate_presigned_post(
                Bucket=self.bucket,
                Key=self.staging_key(upload_id),
                Conditions=[["content-length-range", size, size]],
                ExpiresIn=DIRECT_UPLOAD_SECONDS,
            )
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "파일 저장소에 연결하지 못했습니다. 다시 시도해 주세요.") from error
        return {"url": post["url"], "fields": post["fields"]}

    def open_staged(self, upload_id):
        """(length, body) of an uploaded staging object. The caller closes the body."""
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=self.staging_key(upload_id))
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                raise HTTPException(
                    409, "저장소에 올라간 파일을 찾지 못했습니다. 다시 올려 주세요."
                ) from error
            raise HTTPException(503, "파일을 저장소에서 읽지 못했습니다. 다시 시도해 주세요.") from error
        except BotoCoreError as error:
            raise HTTPException(503, "파일을 저장소에서 읽지 못했습니다. 다시 시도해 주세요.") from error
        return result["ContentLength"], result["Body"]

    def drop_staged(self, upload_id):
        if self.client is None:
            return
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self.staging_key(upload_id))
        except (HTTPException, BotoCoreError, ClientError):
            pass  # the bucket's staging/ lifecycle rule removes it within a day

    def download_url(self, version):
        """A short-lived signed S3 link for a large stored file, or None to stream it through the API."""
        if self.client is None or version["size"] <= DIRECT_DOWNLOAD_BYTES:
            return None
        name = quote(version["filename"], safe="")
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self.bucket,
                    "Key": f"{self.prefix}/{self.path(version['storage_key']).name}",
                    "ResponseContentDisposition": f"attachment; filename*=UTF-8''{name}",
                    "ResponseContentType": "application/octet-stream",
                    "ResponseCacheControl": "no-store",
                },
                ExpiresIn=120,
            )
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(503, "파일 저장소에 연결하지 못했습니다. 다시 시도해 주세요.") from error

    def discard(self, key):
        """Remove a stored file for good (permanent deletion from the trash). Best effort:
        a file that is already gone, or a storage hiccup, leaves the database decision intact."""
        try:
            self.path(key).unlink(missing_ok=True)
        except (HTTPException, OSError):
            pass
        if self.client is not None:
            try:
                self.client.delete_object(Bucket=self.bucket, Key=f"{self.prefix}/{key}")
            except (BotoCoreError, ClientError):
                pass

    def response(self, version, **options):
        with ExitStack() as resources:
            path = resources.enter_context(self.verified(version))
            return FileResponse(path, background=BackgroundTask(resources.pop_all().close), **options)
