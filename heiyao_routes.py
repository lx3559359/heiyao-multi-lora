"""Loopback-only endpoints for importing from the Heiyao website."""
import asyncio
from functools import partial, wraps
import ipaddress
import re
from urllib.parse import urlsplit

from aiohttp import web

from .civitai import Civitai
from .download_jobs import DownloadJobs
from .favorite_works import FavoriteWorks
from .heiyao_import import HeiyaoError, Site, UUID
from .heiyao_versions import inspect_slot
from .prompt_stack import lora_key
from .runtime_storage import lora_catalog, resolve_lora


def assert_loopback(request):
    try:
        address = ipaddress.ip_address(request.remote)
        host = urlsplit("//" + request.host)
        origin_ok = request.headers.get("Origin") == f"{request.scheme}://{request.host}"
        if (address.is_loopback and host.hostname in {"localhost", "127.0.0.1", "::1"}
                and not host.username and (request.method == "GET" or origin_ok)):
            return
    except (TypeError, ValueError):
        pass
    raise HeiyaoError("请从本机 localhost 或 127.0.0.1 打开 ComfyUI 使用官网导入", 403)


def register_website_routes(app, routes, package, state, library, head_library, root, extensions, website_triggers):
    if root is None:
        return False
    site = Site(root, state, index_path=package / "data" / "heiyao_verified_weights.json",
                local_loras=partial(lora_catalog, root, extensions))
    civitai = Civitai(root, state)
    app.on_cleanup.extend((site.close, civitai.close))
    transfers = {}
    favorites = FavoriteWorks(state / "favorite_works.json")
    trigger_sync = asyncio.Lock()

    def guarded(handler):
        @wraps(handler)
        async def run(request):
            try:
                assert_loopback(request)
                data = await handler(request)
                return web.json_response(data, headers={"Cache-Control": "no-store"})
            except HeiyaoError as error:
                return web.json_response({"message": str(error), "code": error.code}, status=error.status)
            except (ValueError, TypeError):
                return web.json_response({"message": "官网导入参数或响应格式异常"}, status=400)
            except OSError:
                return web.json_response({"message": "无法读写 ComfyUI 的 LoRA 文件"}, status=500)
        return run

    async def body(request):
        data = await request.json()
        if not isinstance(data, dict):
            raise HeiyaoError("官网导入参数格式错误")
        return data

    @routes.get("/personal-lora/site/civitai/search")
    @guarded
    async def civitai_search(request):
        return await civitai.search(request.query.get("q", "").strip(), request.query.get("base", "").strip(),
                                    request.query.get("cursor", ""), request.query.get("mature") == "true",
                                    anonymous_only=request.query.get("anonymous") == "true")

    @routes.get("/personal-lora/site/civitai/model/{model_id}")
    @guarded
    async def civitai_detail(request):
        return await civitai.detail(request.match_info["model_id"], request.query.get("mature") == "true")

    @routes.post("/personal-lora/site/civitai/access")
    @guarded
    async def civitai_access(request):
        versions = (await body(request)).get("versions")
        if (not isinstance(versions, list) or not 1 <= len(versions) <= 12
                or any(not isinstance(version, dict) for version in versions)):
            raise HeiyaoError("Civitai 版本权限查询参数无效")
        statuses = await asyncio.gather(*(civitai.download_access(version.get("id"), version.get("fileId"))
                                          for version in versions))
        return {"versions": {str(version.get("id")): status for version, status in zip(versions, statuses)}}

    @routes.post("/personal-lora/site/civitai/key")
    @guarded
    async def civitai_key(request):
        return civitai.authorize((await body(request)).get("key"))

    async def download_civitai(data, progress=None):
        if data.get("download") is not True:
            raise HeiyaoError("请选择 Civitai LoRA 版本并确认下载")
        return await civitai.download(data.get("id"), data.get("sha256"), progress)

    @routes.post("/personal-lora/site/civitai/download")
    @guarded
    async def civitai_download(request):
        return await download_civitai(await body(request))

    @routes.get("/personal-lora/site/search")
    @guarded
    async def search(request):
        return {"items": await site.search(request.query.get("q", "").strip())}

    @routes.get("/personal-lora/site/role/{resource_id}")
    @guarded
    async def detail(request):
        return await site.detail(request.match_info["resource_id"])

    @routes.post("/personal-lora/site/login")
    @guarded
    async def login(request):
        data = await body(request)
        return {"session": await site.login(data.get("username"), data.get("password"))}

    @routes.post("/personal-lora/site/membership")
    @guarded
    async def membership(request):
        return await site.membership((await body(request)).get("session"))

    @routes.post("/personal-lora/site/logout")
    @guarded
    async def logout(request):
        await site.logout((await body(request)).get("session"))
        return {"ok": True}

    @routes.get("/personal-lora/site/progress/{transfer_id}")
    @guarded
    async def download_progress(request):
        state = transfers.get(request.match_info["transfer_id"])
        if state is None:
            raise HeiyaoError("下载进度暂不可用", 404)
        return state

    async def import_model(data, versioned=False, expected_sha=None, progress=None):
        resource_id = data.get("id")
        if not isinstance(resource_id, str):
            raise HeiyaoError("请选择官网 LoRA")
        allow_download = data.get("download") is True
        transfer_id = data.get("progressId") if allow_download and progress is None else None
        report = progress
        if transfer_id is not None:
            if not isinstance(transfer_id, str) or not re.fullmatch(UUID, transfer_id):
                raise HeiyaoError("下载进度编号格式错误")
            if transfer_id in transfers:
                raise HeiyaoError("此下载正在处理中", 409)

            def report(phase, received=0, total=None):
                transfers[transfer_id] = {"phase": phase, "received": received, "total": total}

            report("prepare")
        try:
            name, resource, reused = await site.import_weight(
                resource_id, data.get("session"), allow_download=allow_download,
                renew_ticket=data.get("renewTicket") is True,
                versioned=versioned, expected_sha=expected_sha, progress=report,
            )
        finally:
            if transfer_id is not None:
                transfers.pop(transfer_id, None)
        path = resolve_lora(root, name, extensions)
        if path is None:
            raise HeiyaoError("ComfyUI 还未登记该权重路径", 409)
        # Matching the existing or newly downloaded weight was part of import_weight.
        signature = website_triggers.signature(name)
        entry = website_triggers.record(name, resource, signature)
        if entry is not None:
            website_triggers.save({name: entry})
        return {"name": name, "prompt": resource.prompt, "head_prompt": resource.head_prompt, "reused": reused}

    @routes.post("/personal-lora/site/import")
    @guarded
    async def import_role(request):
        return await import_model(await body(request))

    @routes.get("/personal-lora/site/library")
    @guarded
    async def check_library(request):
        return await site.compare_library()

    @routes.get("/personal-lora/site/favorites")
    @guarded
    async def saved_favorites(request):
        return {"works": favorites.read()}

    @routes.post("/personal-lora/site/favorites")
    @guarded
    async def update_favorite(request):
        data = await body(request)
        return {"works": favorites.set(data.get("work"), data.get("favorited"))}

    @routes.post("/personal-lora/site/triggers/sync")
    @guarded
    async def sync_triggers(request):
        await body(request)
        if trigger_sync.locked():
            raise HeiyaoError("官网触发词正在更新", 409)
        async with trigger_sync:
            return await website_triggers.sync(site, library, head_library)

    @routes.post("/personal-lora/site/library/download")
    @guarded
    async def download_missing(request):
        return await download_compared(await body(request))

    async def download_compared(data, progress=None):
        expected_sha = data.get("sha256")
        if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            raise HeiyaoError("请先比对官网目录，再勾选缺少的 LoRA")
        return await import_model(data, versioned=True, expected_sha=expected_sha, progress=progress)

    async def slot_info(raw_name):
        name = lora_key(raw_name)
        if not name:
            raise HeiyaoError("请先选择一个 LoRA")
        return await inspect_slot(site, name, resolve_lora(root, name, extensions))

    @routes.get("/personal-lora/site/update")
    @guarded
    async def check_update(request):
        return await slot_info(request.query.get("name"))

    @routes.post("/personal-lora/site/update")
    @guarded
    async def download_update(request):
        return await download_new_version(await body(request))

    async def download_new_version(data, progress=None):
        info = await slot_info(data.get("name"))
        latest = info.get("latest")
        if info["state"] != "update" or not latest["available"] or latest["id"] != data.get("id"):
            raise HeiyaoError("可用版本已变化，请重新检查官网新版", 409)
        custom = {}
        if data.get("switch") is True:
            current = info["current"]
            source = None
            if site.index.get(current["id"], {}).get("version") == current["version"]:
                try:
                    source = await site.resource(current["id"])
                except HeiyaoError:
                    pass
            custom = {"short": library.custom(current["name"], source.prompt if source else None),
                      "head": head_library.custom(current["name"], source.head_prompt if source else None)}
        imported = await import_model(data, versioned=True, progress=progress)
        return {**imported, "custom": custom}

    operations = {
        "import": lambda data, report: import_model(data, progress=report),
        "library/download": download_compared,
        "update": download_new_version,
        "civitai/download": download_civitai,
    }
    jobs = DownloadJobs(state / "download_jobs.json", operations)
    app.on_shutdown.append(jobs.close)

    @routes.get("/personal-lora/site/downloads")
    @guarded
    async def active_downloads(request):
        return jobs.summary()

    @routes.post("/personal-lora/site/downloads")
    @guarded
    async def start_download(request):
        data = await body(request)
        return jobs.start(data.get("jobId"), data.get("operation"), data.get("args"), data.get("title"))

    @routes.get("/personal-lora/site/downloads/{job_id}")
    @guarded
    async def download_job(request):
        return jobs.public(jobs.find(request.match_info["job_id"]), detail=True)

    @routes.post("/personal-lora/site/downloads/{job_id}/pause")
    @guarded
    async def pause_download(request):
        return jobs.pause(request.match_info["job_id"])

    @routes.post("/personal-lora/site/downloads/{job_id}/retry")
    @guarded
    async def retry_download(request):
        data = await body(request)
        return jobs.retry(request.match_info["job_id"], data.get("session"), data.get("renewTicket") is True)

    return True
