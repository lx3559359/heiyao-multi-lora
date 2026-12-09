"""Civitai.red catalog and verified standalone LoRA downloads."""
import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import math
import os
from pathlib import PureWindowsPath
import re
from time import monotonic
from urllib.parse import urlencode, urljoin, urlsplit
from weakref import WeakValueDictionary

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar
from yarl import URL

if __package__:
    from .heiyao_import import HeiyaoError, Site
    from .transfer_storage import commit_weight, verified
else:
    from heiyao_import import HeiyaoError, Site
    from transfer_storage import commit_weight, verified


ORIGIN = "https://civitai.red"


def identifier(value):
    if type(value) is int and 0 < value < 2 ** 53:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,15}", value) and int(value) < 2 ** 53:
        return int(value)
    raise HeiyaoError("Civitai 模型或版本编号无效")


def images(version, mature, width):
    urls = []
    for image in version.get("images") or []:
        if image.get("type", "image") != "image" or (not mature and image.get("nsfwLevel") not in (0, 1)):
            continue
        url = image.get("url")
        if not isinstance(url, str):
            continue
        location = urlsplit(url)
        if location.scheme != "https" or location.netloc != "image.civitai.com":
            continue
        thumbnail = re.sub(r"/(?:original=true|width=\d+)/", f"/width={width}/", url, count=1)
        if thumbnail not in urls:
            urls.append(thumbnail)
        if len(urls) == 24:
            break
    return urls


@dataclass(frozen=True)
class Weight:
    file_id: int
    name: str
    size: int
    sha256: str


def primary_weight(version):
    eligible = []
    for file in version.get("files") or []:
        name = file.get("name")
        size_kb = file.get("sizeKB")
        digest = (file.get("hashes") or {}).get("SHA256")
        file_id = file.get("id")
        if (file.get("type") != "Model" or not isinstance(name, str) or not name.lower().endswith(".safetensors")
                or type(size_kb) not in (int, float) or not math.isfinite(size_kb) or size_kb <= 0
                or not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
                or type(file_id) is not int or file_id <= 0):
            continue
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name[:-12]).strip(" .")[:150].rstrip(" .") or "lora"
        if PureWindowsPath(stem).is_reserved():
            stem = "_" + stem
        eligible.append((file.get("primary") is True, Weight(file_id, stem + ".safetensors",
                                                            round(size_kb * 1024), digest.lower())))
    return max(eligible, key=lambda item: item[0])[1] if eligible else None


def trained_words(version):
    return ", ".join(word.strip() for word in version.get("trainedWords") or []
                     if isinstance(word, str) and word.strip())


def version_view(version, mature):
    weight = primary_weight(version)
    return {
        "id": identifier(version.get("id")), "title": version.get("name") or "未命名版本",
        "base": version.get("baseModel") or "", "images": images(version, mature, 900),
        "prompt": trained_words(version),
        "file": weight.name if weight else None, "bytes": weight.size if weight else None,
        "sha256": weight.sha256 if weight else None, "fileId": weight.file_id if weight else None,
    }


def cdn_url(value):
    location = urlsplit(value)
    host = location.hostname or ""
    return (location.scheme == "https" and location.netloc == host
            and (host in {"civitai.com", "civitai.red"}
                 or host.endswith((".civitai.com", ".civitai.red"))))


class Civitai:
    def __init__(self, root, state, *, origin=ORIGIN):
        self.root = root.resolve()
        self.parts = state.resolve() / "civitai-parts"
        self.session = None
        self.download_slots = asyncio.Semaphore(2)
        self.origin = origin
        self.token = os.getenv("CIVITAI_TOKEN") or ""
        self.locks = WeakValueDictionary()
        self.access_slots = asyncio.Semaphore(6)
        self.access_locks = WeakValueDictionary()
        self.access_cache = OrderedDict()

    def http(self):
        if self.session is None or self.session.closed:
            self.session = ClientSession(timeout=ClientTimeout(total=18), cookie_jar=DummyCookieJar())
        return self.session

    async def close(self, _app=None):
        if self.session is not None:
            await self.session.close()

    def authorize(self, token):
        if not isinstance(token, str) or (token and not re.fullmatch(r"[A-Za-z0-9._~-]{1,512}", token)):
            raise HeiyaoError("Civitai API Key 格式无效")
        self.token = token
        return {"configured": bool(token)}

    async def json(self, path, params=None):
        try:
            async with self.http().get(self.origin + "/api/v1/" + path, params=params, allow_redirects=False,
                                       headers={"Accept": "application/json"}) as response:
                if response.status == 404:
                    raise HeiyaoError("Civitai 上没有找到此 LoRA 或版本", 404)
                if response.status == 429:
                    raise HeiyaoError("Civitai 查询过于频繁，请稍后再试", 429)
                if response.status != 200:
                    raise HeiyaoError(f"Civitai 查询返回 HTTP {response.status}", 502)
                return await response.json()
        except HeiyaoError:
            raise
        except (ClientError, asyncio.TimeoutError, ValueError) as error:
            raise HeiyaoError("连接 Civitai 失败，请检查网络后重试", 502) from error

    def download_url(self, version_id, file_id):
        return self.origin + f"/api/download/models/{version_id}?" + urlencode({"fileId": file_id})

    async def download_access_headers(self, version_id, file_id):
        url = self.download_url(version_id, file_id)
        timeout = ClientTimeout(total=5)
        try:
            for hop in range(5):
                async with self.http().head(URL(url, encoded=True), allow_redirects=False, timeout=timeout) as response:
                    if response.status == 401 and hop == 0:
                        return "key"
                    if response.status == 200 and response.content_type in (
                            "application/octet-stream", "application/x-safetensors") and response.content_length:
                        return "public"
                    if response.status not in (301, 302, 303, 307, 308):
                        break
                    url = urljoin(url, response.headers.get("Location", ""))
                    if not cdn_url(url):
                        break
        except (ClientError, asyncio.TimeoutError, ValueError):
            pass
        return "unknown"

    async def download_access(self, version_id, file_id):
        version_id, file_id = identifier(version_id), identifier(file_id)
        key = (version_id, file_id)
        async with self.access_locks.setdefault(key, asyncio.Lock()):
            cached = self.access_cache.get(key)
            if cached and cached[1] > monotonic():
                self.access_cache.move_to_end(key)
                return cached[0]
            async with self.access_slots:
                rate_limited = False
                try:
                    data = await asyncio.wait_for(self.json(f"model-versions/mini/{version_id}",
                                                            {"modelFileId": file_id}), timeout=8)
                    if data.get("checkPermission") is True or data.get("availability") == "Private":
                        status = "restricted"
                    elif data.get("requireAuth") is True:
                        status = "key"
                    elif (data.get("requireAuth") is False and data.get("checkPermission") is False
                          and data.get("downloadUrls")):
                        status = "public"
                    else:
                        status = "unknown"
                except HeiyaoError as error:
                    status = "unavailable" if error.status == 404 else "unknown"
                    rate_limited = error.status == 429
                except asyncio.TimeoutError:
                    status = "unknown"
                if status == "unknown" and not rate_limited:
                    status = await self.download_access_headers(version_id, file_id)
            self.access_cache[key] = (status, monotonic() + (20 if status == "unknown" else 300))
            self.access_cache.move_to_end(key)
            if len(self.access_cache) > 1024:
                self.access_cache.popitem(last=False)
            return status

    async def first_anonymous_version(self, versions):
        for version in versions:
            weight = primary_weight(version)
            if weight and await self.download_access(version.get("id"), weight.file_id) == "public":
                return version
        return None

    async def search(self, query, base, cursor, mature, *, anonymous_only=False):
        params = {"limit": 12 if anonymous_only else 24, "types": "LORA", "nsfw": str(mature).lower()}
        params.update({key: value for key, value in (("query", query[:160]), ("baseModels", base[:80]),
                       ("cursor", cursor[:1600])) if value})
        result = await self.json("models", params)

        async def card(model):
            if model.get("type") != "LORA" or (model.get("nsfw") and not mature):
                return None
            versions = model.get("modelVersions") or []
            matching = [version for version in versions if not base or version.get("baseModel") == base]
            first = matching[0] if matching else None
            if anonymous_only:
                first = await self.first_anonymous_version(matching)
                if first is None:
                    return None
            display = [first, *(version for version in versions if version is not first)] if first else versions
            covers = (images(version, mature, 384) for version in display)
            cover = next((urls[0] for urls in covers if urls), None)
            base_name = display[0].get("baseModel", "") if display else ""
            item = {"id": identifier(model.get("id")), "title": model.get("name") or "LoRA",
                    "author": (model.get("creator") or {}).get("username") or "",
                    "base": base_name, "poster": cover}
            if anonymous_only:
                item["anonymousVersion"] = identifier(first.get("id"))
            return item

        cards = await asyncio.gather(*(card(model) for model in result.get("items") or []))
        return {"items": [item for item in cards if item], "cursor": (result.get("metadata") or {}).get("nextCursor")}

    async def detail(self, model_id, mature):
        model_id = identifier(model_id)
        model = await self.json(f"models/{model_id}")
        if model.get("type") != "LORA" or (model.get("nsfw") and not mature):
            raise HeiyaoError("此 LoRA 不在当前可见的目录中", 404)
        return {"id": model_id, "title": model.get("name") or "LoRA", "url": f"{ORIGIN}/models/{model_id}",
                "hasKey": bool(self.token),
                "versions": [version_view(version, mature) for version in model.get("modelVersions") or []]}

    async def download(self, version_id, expected_sha, progress=None):
        version_id = identifier(version_id)
        version = await self.json(f"model-versions/{version_id}")
        weight = primary_weight(version)
        if (version.get("id") != version_id or (version.get("model") or {}).get("type") != "LORA" or not weight):
            raise HeiyaoError("此版本没有可校验的独立 LoRA 权重", 409)
        if expected_sha != weight.sha256:
            raise HeiyaoError("Civitai 版本文件已变化，请重新打开卡片核对", 409, "CIVITAI_VERSION_CHANGED")

        name = f"Civitai/{version_id}-{weight.file_id}/{weight.name}"
        destination = self.root / name
        partial = self.parts / f"{version_id}-{weight.file_id}-{weight.sha256}.part"
        if (not destination.resolve().is_relative_to(self.root)
                or not partial.resolve().is_relative_to(self.parts.parent)):
            raise HeiyaoError("Civitai 权重路径超出配置目录", 409)
        async with self.locks.setdefault((version_id, weight.file_id), asyncio.Lock()):
            reused = destination.exists()
            if reused:
                if not await asyncio.to_thread(verified, destination, weight.size, weight.sha256):
                    raise HeiyaoError("Civitai 目标位置已有不同的文件，请核对后重试", 409)
            else:
                async with self.download_slots:
                    await self.transfer(version_id, weight, partial, progress)
                if progress:
                    progress("verify", weight.size, weight.size)
                if not await asyncio.to_thread(verified, partial, weight.size, weight.sha256):
                    partial.unlink(missing_ok=True)
                    raise HeiyaoError("Civitai 权重大小或 SHA-256 校验失败，请重试", 409, "DOWNLOAD_CHECKSUM")
                await asyncio.to_thread(commit_weight, partial, destination)
                partial.unlink(missing_ok=True)
        return {"name": name, "prompt": trained_words(version), "reused": reused}

    async def transfer(self, version_id, weight, partial, progress):
        partial.parent.mkdir(parents=True, exist_ok=True)
        offset = partial.stat().st_size if partial.exists() else 0
        if offset == weight.size:
            return
        if offset > weight.size:
            partial.unlink()
            offset = 0
        start = self.download_url(version_id, weight.file_id)
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        access = self.access_cache.get((version_id, weight.file_id))
        token = "" if access and access[0] == "public" and access[1] > monotonic() else self.token
        request_url = start
        timeout = ClientTimeout(total=3600, connect=12, sock_read=45)
        try:
            for hop in range(5):
                request_headers = {**headers, "Authorization": "Bearer " + token} if hop == 0 and token else headers
                async with self.http().get(URL(request_url, encoded=True), headers=request_headers, allow_redirects=False,
                                           timeout=timeout) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        request_url = urljoin(request_url, response.headers.get("Location", ""))
                        if not cdn_url(request_url):
                            raise HeiyaoError("Civitai 返回了无法识别的下载地址", 502)
                        continue
                    if response.status in (401, 403) and hop == 0:
                        self.access_cache.pop((version_id, weight.file_id), None)
                        message = ("Civitai 拒绝下载。请检查 API Key 或在原网页确认该版本的下载权限。"
                                   if token else "该版本需要 Civitai 下载权限。请在此窗口填写 API Key 后重试。")
                        raise HeiyaoError(message, response.status, "CIVITAI_AUTH_REQUIRED")
                    if response.status == 416 and offset:
                        response.release()
                        return await self.transfer_full(version_id, weight, partial, progress)
                    await Site.write_download(response, weight, partial, offset, progress)
                    return
        except (ClientError, asyncio.TimeoutError) as error:
            raise HeiyaoError("Civitai 下载连接中断，已保留片段，可继续下载", 502, "DOWNLOAD_INTERRUPTED") from error
        raise HeiyaoError("Civitai 下载跳转次数过多", 502)

    async def transfer_full(self, version_id, weight, partial, progress):
        partial.unlink(missing_ok=True)
        await self.transfer(version_id, weight, partial, progress)
