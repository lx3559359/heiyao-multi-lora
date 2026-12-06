import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from test_loader_cache import load_plugin


FIRST = "11111111-1111-1111-1111-111111111111"
SECOND = "22222222-2222-2222-2222-222222222222"


class DownloadCenterTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        plugin = load_plugin(self.root)
        routes = plugin.register_website_routes.__globals__
        self.queue_type = routes["DownloadJobs"]
        self.favorites_type = routes["FavoriteWorks"]
        self.queue_path = self.root / "download_jobs.json"

    async def test_pausing_one_job_keeps_the_other_and_retries_without_saved_session(self):
        gates = {FIRST: asyncio.Event(), SECOND: asyncio.Event()}
        started = {FIRST: asyncio.Event(), SECOND: asyncio.Event()}
        calls = []

        async def download(args, report):
            key = args["id"]
            calls.append((key, args["session"]))
            report("file", 9, 20)
            started[key].set()
            await gates[key].wait()
            report("verify", 20, 20)
            return {"name": key + ".safetensors"}

        queue = self.queue_type(self.queue_path, {"import": download})
        for key in gates:
            queue.start(key, "import", {"id": key, "download": True, "session": "new-login-token"}, "Role")
            await started[key].wait()
        self.assertEqual(queue.summary()["active"], 2)
        self.assertEqual(queue.pause(FIRST)["phase"], "pausing")
        await asyncio.gather(queue.tasks[FIRST], return_exceptions=True)
        first = queue.public(queue.find(FIRST))
        self.assertEqual((first["phase"], first["received"], first["total"]), ("paused", 9, 20))
        self.assertEqual(queue.find(SECOND)["phase"], "file")
        persisted = self.queue_path.read_text(encoding="utf-8")
        self.assertNotIn("new-login-token", persisted)
        self.assertNotIn("session", persisted)

        queue.retry(FIRST, "current-session", False)
        gates[FIRST].set()
        gates[SECOND].set()
        await asyncio.gather(*queue.tasks.values())
        self.assertEqual(calls.count((FIRST, "current-session")), 1)
        self.assertEqual({row["phase"] for row in queue.summary()["jobs"]}, {"done"})

    async def test_pause_requested_during_authorization_waits_for_ticket_to_be_recorded(self):
        gate = asyncio.Event()
        started = asyncio.Event()
        issued = []

        async def download(_args, report):
            report("authorizing", 0, 20)
            started.set()
            await gate.wait()
            issued.append("stored")
            report("prepare", 0, 20)
            self.fail("A paused job should stop before reading the file")

        queue = self.queue_type(self.queue_path, {"import": download})
        queue.start(FIRST, "import", {"id": FIRST, "download": True}, "Role")
        await started.wait()
        self.assertEqual(queue.pause(FIRST)["phase"], "pausing")
        self.assertFalse(queue.tasks[FIRST].done())
        gate.set()
        await queue.tasks[FIRST]
        await asyncio.sleep(0)
        self.assertEqual(issued, ["stored"])
        self.assertEqual(queue.find(FIRST)["phase"], "paused")

    async def test_failed_job_keeps_reason_and_can_be_resumed_from_persisted_record(self):
        self.queue_path.write_text(json.dumps([{
            "id": FIRST, "operation": "import", "title": "Character", "phase": "error",
            "received": 12, "total": 50, "code": "DOWNLOAD_INTERRUPTED", "message": "连接中断", "updated": 1,
            "args": {"id": FIRST, "download": True},
        }]), encoding="utf-8")
        received = []

        async def download(args, report):
            received.append(args["id"])
            report("resume", 12, 50)
            return {"name": "accepted.safetensors"}

        queue = self.queue_type(self.queue_path, {"import": download})
        self.assertEqual(queue.summary()["jobs"][0]["message"], "连接中断")
        queue.retry(FIRST, None, False)
        await queue.tasks[FIRST]
        await asyncio.sleep(0)
        self.assertEqual(received, [FIRST])
        self.assertEqual(queue.summary()["jobs"][0]["name"], "accepted.safetensors")

    def test_favorite_work_is_persisted_idempotently(self):
        path = self.root / "favorite_works.json"
        favorites = self.favorites_type(path)
        self.assertEqual(favorites.set("仙逆", True), ["仙逆"])
        self.assertEqual(favorites.set("仙逆", True), ["仙逆"])
        self.assertEqual(self.favorites_type(path).read(), ["仙逆"])
        self.assertEqual(favorites.set("仙逆", False), [])
