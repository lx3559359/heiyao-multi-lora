"""Track downloadable LoRAs and pause a single job at a safe boundary."""
import asyncio
import json
import logging
import re
import time

from .heiyao_import import HeiyaoError, UUID
from .transfer_storage import write_receipts


class DownloadPaused(Exception):
    pass


class DownloadJobs:
    terminal = {"done", "error", "paused"}
    retryable = {"paused", "error"}
    public_fields = ("id", "title", "phase", "received", "total", "message", "code", "name", "updated")

    def __init__(self, path, operations):
        self.path = path
        self.operations = operations
        self.tasks = {}
        self.pausing = set()
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            loaded = []
        self.records = {item["id"]: item for item in loaded if self.valid_record(item)} if isinstance(loaded, list) else {}
        for job in self.records.values():
            if job["phase"] not in self.terminal:
                job.update(phase="paused", message="上次运行结束，已保留下载片段")

    def valid_record(self, item):
        return (isinstance(item, dict) and isinstance(item.get("id"), str) and re.fullmatch(UUID, item["id"])
                and isinstance(item.get("operation"), str) and item["operation"] in self.operations
                and isinstance(item.get("args"), dict) and isinstance(item.get("phase"), str)
                and isinstance(item.get("updated"), (int, float)) and isinstance(item.get("title"), str))

    def save(self):
        # Keep incomplete records. Only trim old completed jobs.
        completed = sorted((job for job in self.records.values() if job["phase"] == "done"),
                           key=lambda job: job["updated"], reverse=True)
        for job in completed[128:]:
            self.records.pop(job["id"], None)
        records = [{key: value for key, value in job.items() if key != "receipt"} for job in self.records.values()]
        write_receipts(self.path, records)

    def summary(self):
        jobs = sorted(self.records.values(), key=lambda job: job["updated"], reverse=True)
        return {"active": len(self.tasks), "jobs": [self.public(job) for job in jobs]}

    def public(self, job, *, detail=False):
        result = {key: job[key] for key in self.public_fields if key in job}
        if job["operation"] == "civitai/download":
            result["source"] = "civitai"
        if detail and "receipt" in job:
            result["receipt"] = job["receipt"]
        return result

    def find(self, job_id):
        job = self.records.get(job_id)
        if job is None:
            raise HeiyaoError("找不到这项下载，请从官网卡片重新加入", 404, "DOWNLOAD_JOB_MISSING")
        return job

    def start(self, job_id, operation, args, title):
        if (not isinstance(job_id, str) or not re.fullmatch(UUID, job_id) or not isinstance(operation, str)
                or operation not in self.operations or not isinstance(args, dict) or args.get("download") is not True):
            raise HeiyaoError("下载任务参数无效")
        if job_id in self.records:
            return self.public(self.records[job_id], detail=True)
        self.check_capacity()
        replay = {key: args[key] for key in ("id", "sha256", "name", "switch") if key in args}
        replay["download"] = True
        label = title.strip()[:180] if isinstance(title, str) and title.strip() else "官网 LoRA"
        job = self.records[job_id] = {"id": job_id, "title": label, "operation": operation, "args": replay,
                                      "phase": "prepare", "received": 0, "total": None, "updated": time.time()}
        try:
            self.launch(job, args.get("session"), args.get("renewTicket") is True)
        except OSError:
            self.records.pop(job_id, None)
            raise
        return self.public(job, detail=True)

    def check_capacity(self):
        if len(self.tasks) >= 32:
            raise HeiyaoError("下载队列已满，稍后可重试", 429, "DOWNLOAD_QUEUE_BUSY")

    def launch(self, job, session, renew_ticket):
        job_id = job["id"]
        previous = (job["phase"], job.get("message"), job.get("code"), job["updated"])
        job.update(phase="prepare", message="", code="", updated=time.time())
        try:
            self.save()
        except OSError:
            phase, message, code, updated = previous
            job.update(phase=phase, message=message, code=code, updated=updated)
            raise

        def report(phase, received=0, total=None):
            if job_id in self.pausing:
                raise DownloadPaused
            job["phase"] = phase
            if total is not None:
                job.update(received=received, total=total)

        async def run():
            args = {**job["args"], "session": session, "renewTicket": renew_ticket}
            try:
                receipt = await self.operations[job["operation"]](args, report)
                job.update(phase="done", receipt=receipt, name=receipt.get("name"))
                if job["total"] is not None:
                    job["received"] = job["total"]
            except (asyncio.CancelledError, DownloadPaused):
                job.update(phase="paused", message="已暂停，下载片段已保留")
            except HeiyaoError as error:
                job.update(phase="error", message=str(error), code=error.code)
                logging.getLogger(__name__).info("黑曜 LoRA 下载任务结束：%s", error.code)
            except (OSError, TypeError, ValueError):
                job.update(phase="error", message="无法完成下载。请检查本地空间、路径和官网连接后重试",
                           code="DOWNLOAD_FAILED")
                logging.getLogger(__name__).warning("黑曜 LoRA 下载任务未完成", exc_info=True)
            except Exception:
                job.update(phase="error", message="下载任务异常，请重试", code="DOWNLOAD_FAILED")
                logging.getLogger(__name__).exception("黑曜 LoRA 下载任务异常")

        task = self.tasks[job_id] = asyncio.create_task(run())
        task.add_done_callback(lambda _task: self.finish(job))

    def finish(self, job):
        self.tasks.pop(job["id"], None)
        self.pausing.discard(job["id"])
        if job["phase"] == "pausing":
            job.update(phase="paused", message="已暂停，下载片段已保留")
        job["updated"] = time.time()
        try:
            self.save()
        except OSError:
            logging.getLogger(__name__).warning("无法保存黑曜下载任务记录", exc_info=True)

    def pause(self, job_id):
        job = self.find(job_id)
        task = self.tasks.get(job_id)
        phase = job["phase"]
        if task is None or task.done() or phase in self.terminal or phase == "pausing":
            return self.public(job)
        if phase == "verify":
            raise HeiyaoError("文件正在校验并写入成品，请等待这一项完成", 409, "DOWNLOAD_VERIFYING")
        self.pausing.add(job_id)
        job.update(phase="pausing", message="正在保存下载片段", updated=time.time())
        if phase != "authorizing":
            task.cancel()
        return self.public(job)

    def retry(self, job_id, session, renew_ticket):
        job = self.find(job_id)
        if job["phase"] not in self.retryable:
            return self.public(job)
        if job_id not in self.tasks:
            self.check_capacity()
            self.launch(job, session, renew_ticket)
        return self.public(job)

    async def close(self, _app):
        running = self.tasks.copy()
        for job_id in running:
            if self.records[job_id]["phase"] != "verify":
                self.pause(job_id)
        await asyncio.gather(*running.values(), return_exceptions=True)
