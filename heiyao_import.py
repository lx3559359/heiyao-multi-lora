"""Read the Heiyao catalog and import checksum-pinned website LoRAs."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4
from weakref import WeakValueDictionary

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar
from yarl import URL

if __package__:
    from .transfer_storage import commit_weight, stream_start, verified, write_receipts
else:
    from transfer_storage import commit_weight, stream_start, verified, write_receipts


SITE = "https://openheiyao.top"
CATALOG = "/v2/curated-resources"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
POSTER = re.compile(r"/v1/curated-resource-media/" + UUID + r"\?variant=POSTER&sig=[A-Za-z0-9_-]{43}")
VERSION = r"(?<![A-Za-z0-9])v\d{1,5}(?!\d)"
WORK_TITLE = re.compile(r"《([^》]{1,50})》")
BASE_MODELS = (
    (r"\bKrea\s*2(?:\s+(?:RAW|LARGE))?\b", "Krea 2"),
    (r"\bAnima\b", "Anima"),
    (r"\b(?:SDXL|SD\s*XL)\b", "SDXL"),
    (r"\bFLUX(?:\s*[. -]?\s*[12])?\b", "FLUX"),
    (r"\bZ[ -]?Image\b", "Z-Image"),
    (r"\bQwen[ -]Image\b", "Qwen-Image"),
    (r"\bLTX[ -]?2\b", "LTX-2"),
    (r"\bSD\s*1\.5\b", "SD 1.5"),
)
CHUNK_SIZE = 1024 * 1024
MAX_DOWNLOADS = 2
DELIVERY_HEADER = "X-Heiyao-Weight-Delivery"
CDN_HOST = re.compile(r"cdn-lfs(?:-[a-z0-9-]+)?\.modelscope\.cn")
WEIGHT_NAME = re.compile(r'[^\\/:*?"<>|\x00-\x1f]+\.safetensors', re.I)
TOKEN = re.compile(r"[A-Za-z0-9._~-]{1,4096}")
SEARCH_ALIASES = {"黑曜古风真人": "黑曜真人古风", "古风真人": "真人古风"}
FULL_SECTION = re.compile(r"^\s*完整触发提示词(?:\s*[\(（【][^\)）】]*[\)）】])?\s*[:：]\s*(.*)$")
SHORT_SECTION = re.compile(r"^\s*简短触发词(?:\s*[\(（【][^\)）】]*[\)）】])?\s*(?:[:：]\s*(.*))?$")
HEAD_SECTION = re.compile(r"^\s*完整头部特征触发词(?:[^:：]*[:：]\s*(.*)|\s*(?:[（(【][^）)】]*[）)】])?)$")
OTHER_SECTION = re.compile(r"^[\u3400-\u9fff][^:：]{0,30}[:：]")
LIVE_PIN_HEADING = re.compile(r"^\s*官网导入校验\s*[:：]")
LIVE_PIN_FIELDS = re.compile(r"\s*(v\d{1,5}|官网发布版)\s*\|\s*([1-9]\d{0,17})\s*\|\s*([0-9a-f]{64})\s*\|\s*(.+?)\s*")
MESSAGES = {
    "ACCOUNT_INVALID_CREDENTIALS": "官网账号或密码不正确",
    "DOWNLOAD_MEMBERSHIP_REQUIRED": "官网账号需要具备此 LoRA 的会员下载权益",
    "DOWNLOAD_QUOTA_EXHAUSTED": "当前官网账号的 LoRA 下载额度已用完",
}


class HeiyaoError(ValueError):
    def __init__(self, message, status=400, code="IMPORT_ERROR"):
        super().__init__(message)
        self.status = status
        self.code = code


def lookup_id(value):
    if re.fullmatch(UUID, value):
        return value
    url = urlsplit(value)
    match = re.fullmatch(r"lora/(" + UUID + r")", url.fragment)
    if url.scheme == "https" and url.netloc == "openheiyao.top" and url.path in ("", "/") and match:
        return match[1]
    return None


def section_prompt(summary, section, *, single_line=False):
    lines = summary.splitlines()
    for number, line in enumerate(lines):
        match = section.match(line)
        if not match:
            continue
        first = (match[1] or "").strip()
        if single_line and first:
            return first
        parts = [first] if first else []
        for next_line in lines[number + 1:]:
            value = next_line.strip()
            if (OTHER_SECTION.match(value) or SHORT_SECTION.fullmatch(value) or HEAD_SECTION.fullmatch(value)
                    or (parts and not value)):
                break
            if value:
                if single_line or match[1] is None:
                    return value
                parts.append(value)
        if parts:
            return "\n".join(parts)
    return ""


def full_prompt(summary):
    prompt = section_prompt(summary, FULL_SECTION)
    if not prompt:
        raise HeiyaoError("官网详情没有可识别的完整触发提示词")
    return prompt


def website_prompt(summary):
    short = section_prompt(summary, SHORT_SECTION, single_line=True)
    if short:
        return short
    try:
        return full_prompt(summary)
    except HeiyaoError:
        if re.search(r"(?:^|[，,。；;])\s*(?:未记录固定触发词|无需固定触发词|无固定触发词)(?:[。.!！]|$)", summary):
            return ""
        raise


def website_head_prompt(summary):
    return section_prompt(summary, HEAD_SECTION)


def website_weight_pin(title, summary):
    lines = [LIVE_PIN_HEADING.sub("", line, count=1) for line in summary.splitlines() if LIVE_PIN_HEADING.match(line)]
    if not lines:
        return None
    match = LIVE_PIN_FIELDS.fullmatch(lines[0]) if len(lines) == 1 else None
    if match is None or not WEIGHT_NAME.fullmatch(match[4]):
        raise HeiyaoError("官网权重校验信息格式无效", 409)
    version, size, sha256, name = match.groups()
    titled_version = re.search(VERSION, title, re.I)
    if titled_version and titled_version[0].lower() != version:
        raise HeiyaoError("官网条目版本与已校验的权重登记不一致", 409)
    return {"title": title, "version": version, "name": name, "bytes": int(size), "sha256": sha256}


def membership_view(data):
    month = re.match(r"^\d{4}-(?:0[1-9]|1[0-2])(?=-|$)", str(data.get("monthStart", "")))
    active = data.get("active")
    tier = (data.get("membership") or {}).get("tier")
    lora = data.get("lora") or {}
    used, remaining = lora.get("used"), lora.get("remaining")
    unlimited = active is True and tier == "LIFETIME"
    if (not month or type(active) is not bool or type(used) is not int or used < 0
            or (not unlimited and (type(remaining) is not int or remaining < 0))):
        raise HeiyaoError("官网返回的 LoRA 额度格式无效", 502)
    return {"month": month[0], "active": active, "tier": tier,
            "used": used, "remaining": None if unlimited else remaining, "unlimited": unlimited}


def safe_ticket(resource_id, file_id, path):
    prefix = f"{CATALOG}/{resource_id}/download-files/{file_id}/file?ticket="
    if not isinstance(path, str) or not re.fullmatch(re.escape(prefix) + r"\d{1,12}\.[A-Za-z0-9_-]{43}", path):
        raise HeiyaoError("官网返回的下载授权无效", 502)
    return path


def signed_cdn_location(value):
    if not isinstance(value, str) or len(value) > 8192 or any(ord(char) <= 32 for char in value):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not CDN_HOST.fullmatch(url.hostname or "")
                or url.port not in (None, 443) or url.username is not None or url.fragment
                or not url.path.startswith("/")):
            return None
        signatures = parse_qs(url.query, max_num_fields=24).get("auth_key", [])
    except ValueError:
        return None
    if len(signatures) != 1 or not signatures[0]:
        return None
    return URL(value, encoded=True)


@dataclass(frozen=True)
class Resource:
    id: str
    title: str
    prompt: str | None
    version: str
    name: str
    size: int
    sha256: str
    head_prompt: str = ""

    def destination(self, root, versioned=False):
        folder = root / "黑曜LoRa"
        preferred = folder / self.name
        if not preferred.exists():
            return preferred
        if preferred.resolve().is_relative_to(root) and verify_weight(preferred, self):
            return preferred
        return folder / self.alternate_name()

    def alternate_name(self):
        return f"{Path(self.name).stem}-{self.version}-{self.sha256[:12]}.safetensors"

    def weight_names(self):
        unsuffixed = re.sub(r"_" + re.escape(self.version) + r"(?=\.safetensors$)", "", self.name)
        return self.name, unsuffixed


def verify_weight(path, resource):
    try:
        if path.stat().st_size != resource.size or not path.is_file():
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == resource.sha256
    except FileNotFoundError:
        return False


def fingerprint(stat):
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def matching_weight(root, resource):
    versioned, unversioned = resource.weight_names()
    legacy = root / "黑曜官网" / resource.id
    candidates = (root / versioned, root / unversioned, root / "黑曜LoRa" / versioned,
                  root / "黑曜LoRa" / resource.alternate_name(), legacy / versioned,
                  legacy / f"{resource.version}-{resource.sha256[:12]}" / versioned)
    for path in dict.fromkeys(candidates):
        if path.resolve().is_relative_to(root) and verify_weight(path, resource):
            return path
    return None


def website_token(body, expiry_key):
    token = body.get("accessToken")
    try:
        expiry = datetime.fromisoformat(body.get(expiry_key, "")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        expiry = datetime.min.replace(tzinfo=timezone.utc)
    if not isinstance(token, str) or not TOKEN.fullmatch(token) or expiry <= datetime.now(timezone.utc):
        raise HeiyaoError("官网登录或访客会话响应无效", 502)
    return token, expiry


class Site:
    def __init__(self, root, data_dir, *, index_path=None, local_loras=None):
        self.root = root.resolve()
        self.local_loras = local_loras
        self.data_dir = data_dir
        index = index_path if index_path is not None else data_dir / "heiyao_verified_weights.json"
        self.index = json.loads(index.read_text(encoding="utf-8"))
        self.visitor = None
        self.refresh = None
        self.accounts = {}
        self.account_names = {}
        # A reserved key with no path means issuance was ambiguous or the file ticket stopped working.
        self.receipt_path = data_dir / "download_receipts.json"
        try:
            receipts = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            receipts = {}
        self.download_tickets = receipts if isinstance(receipts, dict) else {}
        self.identity = None
        self._session = None
        self.visitor_lock = asyncio.Lock()
        self.import_locks = WeakValueDictionary()
        self.download_slots = asyncio.Semaphore(MAX_DOWNLOADS)
        self.ticket_lock = asyncio.Lock()
        self.compare_lock = asyncio.Lock()
        self.local_fingerprints = {}
        self.website_pins = {}

    def http(self):
        if self._session is None or self._session.closed:
            self._session = ClientSession(timeout=ClientTimeout(total=18), cookie_jar=DummyCookieJar())
        return self._session

    async def close(self, _app=None):
        if self._session is not None:
            await self._session.close()

    async def json(self, path, token=None, payload=None, *, post=False):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with self.http().request("POST" if post or payload is not None else "GET", SITE + path,
                                           headers=headers, json=payload, allow_redirects=False) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                if response.status == 204 and path == "/v1/accounts/logout":
                    return {}
                if not 200 <= response.status < 300 or not body:
                    code = body.get("code")
                    if not isinstance(code, str) or not re.fullmatch(r"[A-Z_]{1,60}", code):
                        code = "SITE_RESPONSE_ERROR"
                    status = response.status if response.status in (400, 401, 403, 404, 409, 429) else 502
                    raise HeiyaoError(MESSAGES.get(code, f"官网请求失败（{response.status}）"), status, code)
                return body
        except (ClientError, asyncio.TimeoutError) as error:
            raise HeiyaoError("暂时无法连接黑曜官网", 502) from error

    def device(self):
        if self.identity is not None:
            return self.identity
        path = self.data_dir / "heiyao_device.json"
        try:
            identity = json.loads(path.read_text(encoding="utf-8"))
            if not re.fullmatch(UUID, identity["deviceId"]) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", identity["deviceCredential"]):
                raise ValueError
        except FileNotFoundError:
            identity = {"deviceId": str(uuid4()), "deviceCredential": token_urlsafe(32)}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(identity), encoding="utf-8")
        except (KeyError, TypeError, ValueError) as error:
            raise HeiyaoError("本地官网设备配置无法读取", 500) from error
        self.identity = identity
        return identity

    async def visitor_token(self, rejected=None):
        async with self.visitor_lock:
            if self.visitor and self.visitor[0] != rejected and self.visitor[1] > datetime.now(timezone.utc):
                return self.visitor[0]
            device = self.device()
            body = None
            if self.refresh:
                try:
                    body = await self.json("/v1/auth/token/refresh", payload={
                        "deviceId": device["deviceId"], "refreshToken": self.refresh,
                    })
                except HeiyaoError as error:
                    if error.status not in (400, 401, 403):
                        raise
            if body is None:
                body = await self.json("/v1/device-sessions/register", payload={
                    **device, "installChannel": "web-gallery", "appVersion": "0.1.0",
                })
            self.visitor = website_token(body, "accessTokenExpiresAt")
            self.refresh = body.get("refreshToken")
            return self.visitor[0]

    async def read(self, path):
        token = await self.visitor_token()
        try:
            return await self.json(path, token)
        except HeiyaoError as error:
            if error.status != 401:
                raise
        return await self.json(path, await self.visitor_token(rejected=token))

    async def login(self, username, password):
        if (not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}", username)
                or not isinstance(password, str) or not 10 <= len(password) <= 128):
            raise HeiyaoError("请填写有效的官网账号和密码")
        body = await self.json("/v1/accounts/login", await self.visitor_token(),
                               {"username": username, "password": password})
        account = website_token(body, "expiresAt")
        self.accounts = {key: value for key, value in self.accounts.items()
                         if value[1] > datetime.now(timezone.utc)}
        self.account_names = {key: name for key, name in self.account_names.items() if key in self.accounts}
        handle = token_urlsafe(32)
        self.accounts[handle] = account
        self.account_names[handle] = hashlib.sha256(username.encode()).hexdigest()
        return handle

    async def logout(self, handle):
        account = self.accounts.pop(handle, None) if isinstance(handle, str) else None
        if account:
            self.account_names.pop(handle, None)
            try:
                await self.json("/v1/accounts/logout", account[0], post=True)
            except HeiyaoError:
                pass

    async def search(self, query):
        query = SEARCH_ALIASES.get(query, query)
        exact = lookup_id(query)
        if exact:
            items = [await self.read(f"{CATALOG}/{exact}")]
        else:
            if "://" in query or len(query) > 120 or any(ord(char) < 32 for char in query):
                raise HeiyaoError("请填写角色名或黑曜官网 LoRA 详情链接")
            items = await self.search_pages(query)
        results = {item["id"]: self.catalog_card(item) for item in items
                   if isinstance(item, dict) and "LoRA" in item.get("tags", [])
                   and isinstance(item.get("id"), str) and re.fullmatch(UUID, item["id"])
                   and isinstance(item.get("title"), str)}
        newest = {}
        for card in results.values():
            if card["version"]:
                family = re.sub(VERSION, "", card["title"], count=1, flags=re.I)
                family = re.sub(r"\s+", "", family).casefold()
                rank = int(card["version"][1:])
                newest[family] = max(rank, newest.get(family, 0))
                card["family"] = family
        for card in results.values():
            family = card.pop("family", None)
            card["latest"] = family is None or int(card["version"][1:]) == newest[family]
        return sorted(results.values(), key=lambda item: query.casefold() not in item["title"].casefold())

    @staticmethod
    def catalog_card(item):
        title = item["title"]
        version = re.search(VERSION, title, re.I)
        images = item.get("images")
        first_image = images[0] if isinstance(images, list) and images and isinstance(images[0], dict) else {}
        poster = item.get("posterPath") or first_image.get("posterPath")
        work = WORK_TITLE.search(title)
        base = next((name for pattern, name in BASE_MODELS if re.search(pattern, title, re.I)), "未注明")
        if re.search(r"多角色|角色联合|联合\s*LoRA|角色合集", title, re.I):
            kind = "多角色"
        elif "角色" in title:
            kind = "单角色"
        elif re.search(r"风格|光影|人像|身材|美化|曲线|二次元|插画", title):
            kind = "风格与增强"
        elif work:
            kind = "单角色"
        else:
            kind = "其他 LoRA"
        return {"id": item["id"], "title": title, "updatedAt": item.get("updatedAt"),
                "publishedAt": item.get("publishedAt"), "work": work[1] if work else "未注明",
                "base": base, "kind": kind,
                "version": version[0].lower() if version else None,
                "poster": SITE + poster if isinstance(poster, str) and POSTER.fullmatch(poster) else None}

    async def search_pages(self, query):
        params = {"tag": "LoRA", "limit": 50}
        if query:
            params["query"] = query
        items = []
        seen = set()
        while True:
            page = await self.read(CATALOG + "?" + urlencode(params))
            items.extend(page.get("items", []))
            cursor = page.get("nextCursor")
            if not cursor:
                return items
            if not isinstance(cursor, str) or cursor in seen:
                raise HeiyaoError("官网目录分页响应异常，请稍后重试", 502)
            seen.add(cursor)
            params["cursor"] = cursor

    @staticmethod
    def title_matches(record, title):
        version = re.search(VERSION, title, re.I)
        expected = record.get("title")
        return title == expected if expected else bool(version and version[0].lower() == record["version"])

    def compare_weights(self, items, pins):
        verified, unverified = [], []
        for item in items:
            record = pins.get(item["id"])
            if record and self.title_matches(record, item["title"]):
                verified.append((item, record))
            else:
                unverified.append(item)

        sizes = {record["bytes"] for _, record in verified}
        scanned = {}
        files = self.local_loras()
        fingerprints = {}
        for name, path in files.items():
            try:
                stat = path.stat()
                if stat.st_size not in sizes:
                    continue
                signature = fingerprint(stat)
                cached = self.local_fingerprints.get(name)
                if cached and cached[0] == signature:
                    digest = cached[1]
                else:
                    with path.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                scanned[name] = (signature, digest)
                fingerprints.setdefault((stat.st_size, digest), []).append(name)
            except FileNotFoundError:
                continue
        self.local_fingerprints = scanned
        missing, matched = [], []
        for item, record in verified:
            card = {**item, "version": record["version"], "bytes": record["bytes"], "sha256": record["sha256"]}
            names = fingerprints.get((record["bytes"], record["sha256"]))
            if names:
                matched.append({**card, "local_names": names})
            else:
                card["partial_bytes"] = self.partial_bytes(record["sha256"], record["bytes"])
                missing.append(card)
        return {
            "local_count": len(files), "website_count": len(items),
            "matched_count": len(matched),
            "missing": missing, "matched": matched, "unverified": unverified,
        }

    async def compare_library(self):
        async with self.compare_lock:
            items = await self.search("")
            pins = await self.catalog_weights(items)
            return await asyncio.to_thread(self.compare_weights, items, pins)

    async def catalog_weights(self, items):
        limit = asyncio.Semaphore(6)

        async def update(item):
            resource_id, title = item["id"], item["title"]
            revision = item.get("updatedAt")
            cache = self.website_pins.get(resource_id)
            if cache and revision and cache[:2] == (revision, title):
                return resource_id, cache[2]
            known = self.index.get(resource_id)
            if cache is None and known and self.title_matches(known, title):
                return resource_id, known
            try:
                async with limit:
                    detail = await self.read(f"{CATALOG}/{resource_id}")
                if detail.get("id") == resource_id and detail.get("title") == title and "LoRA" in detail.get("tags", []):
                    pin = website_weight_pin(title, detail.get("summary") or "")
                    if pin:
                        self.website_pins[resource_id] = (revision, title, pin)
                        return resource_id, pin
            except HeiyaoError:
                pass
            return resource_id, None

        rows = await asyncio.gather(*(update(item) for item in items))
        return {resource_id: pin for resource_id, pin in rows if pin is not None}

    async def resource(self, resource_id):
        if not re.fullmatch(UUID, resource_id):
            raise HeiyaoError("LoRA 资源 ID 格式不正确")
        detail = await self.read(f"{CATALOG}/{resource_id}")
        title = detail.get("title", "")
        if not isinstance(title, str):
            raise HeiyaoError("官网详情没有有效的 LoRA 标题", 502)
        if detail.get("id") != resource_id or "LoRA" not in detail.get("tags", []):
            raise HeiyaoError("官网详情与所选 LoRA 不一致", 409)
        summary = detail.get("summary") or ""
        record = website_weight_pin(title, summary)
        if record is None:
            record = self.index.get(resource_id)
            if not record:
                raise HeiyaoError("官网还未发布可校验的权重登记", 409)
            if not self.title_matches(record, title):
                raise HeiyaoError("官网条目版本与已校验的权重登记不一致", 409)
        try:
            prompt = website_prompt(summary)
        except HeiyaoError:
            prompt = None
        name = record["name"]
        if not WEIGHT_NAME.fullmatch(name):
            raise HeiyaoError("权重文件名无效", 409)
        return Resource(resource_id, title, prompt, record["version"], name, record["bytes"], record["sha256"],
                        website_head_prompt(summary))

    def local_weight(self, resource):
        if self.local_loras is not None:
            names = (*resource.weight_names(), resource.alternate_name())
            scanned = getattr(self, "local_fingerprints", {})
            for name, path in self.local_loras().items():
                same_name = name.rsplit("/", 1)[-1] in names
                cached = scanned.get(name)
                if cached:
                    try:
                        if cached[0] == fingerprint(path.stat()):
                            if cached[1] == resource.sha256:
                                return name
                            continue
                    except FileNotFoundError:
                        continue
                if same_name and verify_weight(path, resource):
                    return name
            return None
        path = matching_weight(self.root, resource)
        return path.relative_to(self.root).as_posix() if path else None

    async def detail(self, resource_id):
        resource = await self.resource(resource_id)
        existing = await asyncio.to_thread(self.local_weight, resource)
        available = bool(existing or await self.standalone_weight_id(resource))
        return {"title": resource.title, "version": resource.version, "prompt": resource.prompt,
                "head_prompt": resource.head_prompt, "bytes": resource.size, "local": bool(existing), "available": available,
                "partial_bytes": self.partial_bytes(resource.sha256, resource.size) if not existing else 0}

    def account(self, handle):
        account = self.accounts.get(handle) if isinstance(handle, str) else None
        if not account or account[1] <= datetime.now(timezone.utc):
            raise HeiyaoError("请先登录有下载权限的黑曜官网账号", 401, "LOGIN_REQUIRED")
        return account[0]

    async def membership(self, handle):
        token = self.account(handle)
        try:
            return membership_view(await self.json("/v1/accounts/download-membership", token))
        except HeiyaoError as error:
            if error.status == 401:
                raise HeiyaoError("官网登录已过期，请重新登录", 401, "LOGIN_REQUIRED") from error
            raise

    def save_tickets(self):
        write_receipts(self.receipt_path, dict(list(self.download_tickets.items())[-512:]))

    async def ticket(self, handle, resource, file_id, renew):
        token = self.account(handle)
        key = ":".join((self.account_names[handle], resource.id, resource.sha256, file_id))
        async with self.ticket_lock:
            if key in self.download_tickets:
                cached = self.download_tickets[key]
                if cached is not None:
                    return key, safe_ticket(resource.id, file_id, cached)
                if not renew:
                    raise HeiyaoError("上次官网授权需重新申请。勾选允许重新申请，再点击重试", 409, "NEW_TICKET_REQUIRED")
            self.download_tickets[key] = None
            self.save_tickets()
            try:
                endpoint = f"{CATALOG}/{resource.id}/download-files/{file_id}/ticket"
                result = await self.json(endpoint, token, post=True)
                path = safe_ticket(resource.id, file_id, result.get("downloadPath"))
            except HeiyaoError as error:
                if error.status < 500:
                    self.download_tickets.pop(key, None)
                    self.save_tickets()
                    if error.status == 401:
                        raise HeiyaoError("官网登录已过期，请重新登录", 401, "LOGIN_REQUIRED") from error
                    raise
                raise HeiyaoError("官网授权结果暂不明确。请核对额度，再选择是否重新申请", 409, "NEW_TICKET_REQUIRED") from error
            self.download_tickets[key] = path
            self.save_tickets()
            return key, path

    async def standalone_weight_id(self, resource):
        endpoint = f"{CATALOG}/{resource.id}/download-files"
        names = resource.weight_names()
        weights, seen = set(), set()
        path = endpoint
        while True:
            listing = await self.read(path)
            files = listing.get("files")
            if not isinstance(files, list):
                raise HeiyaoError("官网文件清单响应异常，请稍后重试", 502)
            for file in files:
                if (isinstance(file, dict) and file.get("purpose") == "lora_weight"
                        and file.get("access") == "membership" and file.get("downloadAvailable") is True
                        and file.get("displayName") in names
                        and type(file.get("sizeBytes")) is int and file["sizeBytes"] == resource.size
                        and (resource.version == "官网发布版" or file.get("modelVersion") in (None, resource.version))
                        and re.fullmatch(UUID, str(file.get("fileId")))):
                    weights.add(file["fileId"])
            cursor = listing.get("nextCursor")
            if cursor is None:
                return next(iter(weights)) if len(weights) == 1 else None
            if not isinstance(cursor, str) or not 0 < len(cursor) <= 1024 or cursor in seen:
                raise HeiyaoError("官网文件清单分页响应异常，请稍后重试", 502)
            seen.add(cursor)
            path = endpoint + "?" + urlencode({"cursor": cursor})

    async def get_weight(self, resource_id, handle, *, allow_download=False, renew_ticket=False):
        name, resource, reused = await self.import_weight(
            resource_id, handle, allow_download=allow_download, renew_ticket=renew_ticket,
        )
        return name, resource.prompt, reused

    async def import_weight(self, resource_id, handle, *, allow_download=False, renew_ticket=False,
                            versioned=False, expected_sha=None, progress=None):
        resource = await self.resource(resource_id)
        async with self.import_locks.setdefault((resource.sha256, resource.size), asyncio.Lock()):
            if expected_sha is not None and resource.sha256 != expected_sha:
                raise HeiyaoError("官网权重登记已变化，请重新比对后下载", 409)
            existing = await asyncio.to_thread(self.local_weight, resource)
            if existing:
                return existing, resource, True
            if not allow_download:
                raise HeiyaoError("本地同版权重已不可用，请重新选择版本并确认下载", 409)
            destination = resource.destination(self.root, versioned)
            if not destination.resolve().is_relative_to(self.root) or destination.exists():
                raise HeiyaoError("本地同名权重已存在，请先核对文件版本", 409)
            self.account(handle)
            async with self.download_slots:
                file_id = await self.standalone_weight_id(resource)
                if file_id is None:
                    raise HeiyaoError("官网暂无与此版本匹配的独立 LoRA 权重", 409, "STANDALONE_WEIGHT_UNAVAILABLE")
                await self.transfer(handle, resource, destination, renew_ticket, file_id, progress=progress)
            name = destination.relative_to(self.root).as_posix()
            self.local_fingerprints[name] = (fingerprint(destination.stat()), resource.sha256)
            return name, resource, False

    def partial_path(self, sha256, size):
        return self.data_dir / "download-parts" / f"{sha256}-{size}.part"

    def partial_bytes(self, sha256, size):
        try:
            return min(self.partial_path(sha256, size).stat().st_size, size)
        except FileNotFoundError:
            return 0

    async def transfer(self, handle, resource, destination, renew_ticket, file_id, *, progress=None):
        partial = self.partial_path(resource.sha256, resource.size)
        if not partial.resolve().is_relative_to(self.data_dir.resolve()):
            raise HeiyaoError("续传目录不在当前 ComfyUI 用户目录内", 409)
        partial.parent.mkdir(parents=True, exist_ok=True)
        if partial.exists() and partial.stat().st_size > resource.size:
            partial.unlink()
        if not partial.exists() or partial.stat().st_size != resource.size:
            received = partial.stat().st_size if partial.exists() else 0
            if progress is not None:
                progress("authorizing", received, resource.size)
            key, path = await self.ticket(handle, resource, file_id, renew_ticket)
            if progress is not None:
                progress("prepare", received, resource.size)
            for attempt in range(3):
                try:
                    await self.download(path, resource, partial, progress=progress)
                    break
                except HeiyaoError as error:
                    if error.code == "NEW_TICKET_REQUIRED":
                        self.download_tickets[key] = None
                        self.save_tickets()
                    if error.code != "DOWNLOAD_INTERRUPTED" or attempt == 2:
                        raise
                    if progress is not None:
                        progress("retry", partial.stat().st_size if partial.exists() else 0, resource.size)
                    await asyncio.sleep(0.7 * (attempt + 1))
        if progress is not None:
            progress("verify", resource.size, resource.size)
        if not await asyncio.to_thread(verified, partial, resource.size, resource.sha256):
            partial.unlink(missing_ok=True)
            raise HeiyaoError("权重大小或 SHA-256 校验失败，已清除损坏片段，可重新下载", 409, "DOWNLOAD_CHECKSUM")
        try:
            await asyncio.to_thread(commit_weight, partial, destination)
        except FileExistsError as error:
            raise HeiyaoError("下载位置已出现同名权重，可重试以重新核对文件", 409) from error
        partial.unlink(missing_ok=True)

    async def download(self, path, resource, partial, *, progress=None, force_full=False, prefer_cdn=True):
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {"Accept-Encoding": "identity"}
        if offset and not force_full:
            headers["Range"] = f"bytes={offset}-"
        website_headers = {**headers, DELIVERY_HEADER: "signed-cdn"} if prefer_cdn else headers
        try:
            async with self.http().get(SITE + path, headers=website_headers, allow_redirects=False,
                                       timeout=ClientTimeout(total=3600, sock_read=75)) as response:
                if response.status == 416 and offset and not force_full:
                    response.release()
                    return await self.download(path, resource, partial, progress=progress, force_full=True,
                                               prefer_cdn=prefer_cdn)
                if response.status in (401, 403, 410):
                    raise HeiyaoError("原官网授权已失效，已保留已下载部分。允许重新申请后可续传",
                                      409, "NEW_TICKET_REQUIRED")
                if response.status in (408, 429, 500, 502, 503, 504):
                    raise HeiyaoError(f"官网下载暂时不可用（HTTP {response.status}），可重试续传",
                                      502, "DOWNLOAD_INTERRUPTED")
                if response.status != 307 or not prefer_cdn:
                    await self.write_download(response, resource, partial, offset, progress)
                    return
                locations = response.headers.getall("Location", ())
                location = signed_cdn_location(locations[0]) if len(locations) == 1 else None
        except (ClientError, asyncio.TimeoutError) as error:
            raise HeiyaoError("下载连接中断，已保留进度，可重试续传", 502, "DOWNLOAD_INTERRUPTED") from error

        if location is not None:
            try:
                async with self.http().get(location, headers=headers, allow_redirects=False,
                                           timeout=ClientTimeout(total=3600, connect=8, sock_read=35)) as response:
                    expected_status = 206 if "Range" in headers else 200
                    if response.status == expected_status:
                        await self.write_download(response, resource, partial, offset, progress)
                        return
            except (ClientError, asyncio.TimeoutError, HeiyaoError):
                pass  # The same website ticket can continue from the last valid byte range.
        return await self.download(path, resource, partial, progress=progress, force_full=force_full,
                                   prefer_cdn=False)

    @staticmethod
    async def write_download(response, resource, partial, offset, progress):
        try:
            length, end = stream_start(response.status, response.headers, resource.size, offset)
        except ValueError as error:
            raise HeiyaoError(str(error), 502, "DOWNLOAD_RESPONSE_ERROR") from error
        if progress is not None:
            progress("resume" if length else "restart" if offset else "file", length, resource.size)
        with partial.open("ab" if length else "wb") as file:
            async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                if length + len(chunk) > end:
                    raise HeiyaoError("官网下载数据超过登记的字节范围，可重试", 502, "DOWNLOAD_RESPONSE_ERROR")
                file.write(chunk)
                length += len(chunk)
                if progress is not None:
                    progress("file", length, resource.size)
        if length != resource.size:
            raise HeiyaoError("权重尚未接收完整，已保留进度，可重试续传", 502, "DOWNLOAD_INTERRUPTED")
