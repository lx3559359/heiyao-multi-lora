"""Validate download ranges and commit verified LoRA files."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile


def verified(path, size, sha256):
    if path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == sha256


def stream_start(status, headers, size, offset):
    encoded = headers.get("Content-Encoding", "identity").lower() != "identity"
    if encoded and status == 206:
        raise ValueError("官网返回了无法按字节续传的压缩响应")
    if headers.get("Content-Type", "").split(";", 1)[0].lower() in (
        "application/zip", "application/x-zip-compressed", "text/html", "application/json"
    ):
        raise ValueError("官网返回的内容与登记权重不符")
    if status == 200:
        start, end = 0, size
    elif status == 206:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", headers.get("Content-Range", ""))
        if match is None:
            raise ValueError("官网续传响应缺少有效的字节范围")
        start, end, total = (int(value) for value in match.groups())
        if start != offset or not start <= end < total or total != size:
            raise ValueError("官网续传范围与登记的权重不匹配")
        end += 1
    else:
        raise ValueError(f"官网下载文件返回 HTTP {status}")
    length = None if encoded else headers.get("Content-Length")
    if length is not None and (not length.isdecimal() or int(length) != end - start):
        raise ValueError("官网单文件长度与登记权重不符")
    return start, end


def commit_weight(partial, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as stream:
        staging = Path(stream.name)
        try:
            with partial.open("rb") as source:
                shutil.copyfileobj(source, stream, length=4 * 1024 * 1024)
            stream.close()
            if os.name == "nt":
                staging.rename(destination)
            else:
                destination.hardlink_to(staging)
        finally:
            stream.close()
            staging.unlink(missing_ok=True)


def write_receipts(path, receipts):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(receipts, stream)
            stream.close()
            pending.replace(path)
        finally:
            stream.close()
            pending.unlink(missing_ok=True)
