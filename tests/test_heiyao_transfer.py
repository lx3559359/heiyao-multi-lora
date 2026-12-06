import asyncio
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heiyao_import import HeiyaoError, Site, signed_cdn_location

RESOURCE = "7fd546ab-1c65-4772-a56b-511a5c33f908"
SECOND_RESOURCE = "7fd546ab-1c65-4772-a56b-511a5c33f909"
FILENAME = "斗破苍穹_蝶_dpdievex.safetensors"
CHECKPOINT = b"small test checkpoint"
API = "/v2/curated-resources/" + RESOURCE
BUNDLE = API + "/download-files/00000000-0000-4000-8000-000000000000"
WEIGHT_ID = "e623ef82-1bfe-4135-bd68-7d1396533d76"


class WebsiteTransferTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd() / "temp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        data = self.root / "data"
        data.mkdir()
        record = {
            "name": FILENAME, "version": "v001", "bytes": len(CHECKPOINT),
            "sha256": hashlib.sha256(CHECKPOINT).hexdigest(),
        }
        second = {**record, "name": "second.safetensors", "sha256": hashlib.sha256(b"second").hexdigest(), "bytes": 6}
        (data / "heiyao_verified_weights.json").write_text(
            json.dumps({RESOURCE: record, SECOND_RESOURCE: second}), encoding="utf-8",
        )
        self.expires = "2099-01-01T00:00:00Z"
        self.ticket_requests = 0
        self.ticket_paths = []
        self.download_body = CHECKPOINT
        self.download_headers = {}
        self.download_status = 200
        self.ticket_status = 200
        self.ticket_error = "SITE_BUSY"
        self.download_requests = 0
        self.range_headers = []
        self.download_redirect = None
        self.cdn_ranges = []
        self.cdn_unavailable = False
        self.disconnect_first = False
        self.resume_after_disconnect = False
        self.bundle_requests = 0
        self.standalone = True
        self.weight_on_second_page = False
        self.transfer_connections = []
        self.first_started = asyncio.Event()
        self.release_first = None
        self.release_download_remainder = None
        self.site = Site(self.root, data)
        app = web.Application()

        async def guest(request):
            return web.json_response({"accessToken": "visitor-token", "accessTokenExpiresAt": self.expires})

        async def detail(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer visitor-token")
            return web.json_response({"id": request.match_info["id"], "title": "角色 LoRA v001", "tags": ["LoRA"],
                                      "summary": "完整触发提示词：\nOne female character."})

        async def login(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer visitor-token")
            return web.json_response({"accessToken": "account-token", "expiresAt": self.expires})

        async def membership(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer account-token")
            return web.json_response({"monthStart": "2026-11-01", "membership": {"tier": "QUARTERLY"},
                                      "active": True, "lora": {"used": 4, "remaining": 1}})

        async def ticket(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer account-token")
            self.ticket_requests += 1
            self.ticket_paths.append(request.path)
            self.transfer_connections.append(request.transport)
            if self.ticket_status != 200:
                return web.json_response({"code": self.ticket_error}, status=self.ticket_status)
            return web.json_response({"downloadPath": request.path.removesuffix("/ticket") + "/file?ticket=1." + "x" * 43})

        async def download(request):
            self.download_requests += 1
            self.range_headers.append(request.headers.get("Range"))
            self.assertNotIn("Authorization", request.headers)
            self.transfer_connections.append(request.transport)
            if self.download_redirect and request.headers.get("X-Heiyao-Weight-Delivery") == "signed-cdn":
                return web.Response(status=307, headers={"Location": self.download_redirect})
            if request.match_info["id"] == SECOND_RESOURCE:
                return web.Response(body=b"second")
            if self.disconnect_first and self.download_requests == 1:
                stream = web.StreamResponse(headers={"Content-Length": str(len(CHECKPOINT))})
                await stream.prepare(request)
                await stream.write(CHECKPOINT[:5])
                request.transport.close()
                return stream
            if self.disconnect_first and not self.resume_after_disconnect:
                return web.Response(status=503)
            if self.resume_after_disconnect and request.headers.get("Range") == "bytes=5-":
                return web.Response(status=206, body=CHECKPOINT[5:], headers={
                    "Content-Range": f"bytes 5-{len(CHECKPOINT) - 1}/{len(CHECKPOINT)}",
                })
            if self.release_first:
                self.first_started.set()
                await self.release_first.wait()
            if self.release_download_remainder:
                stream = web.StreamResponse(headers={"Content-Length": str(len(CHECKPOINT))})
                await stream.prepare(request)
                await stream.write(CHECKPOINT[:5])
                await self.release_download_remainder.wait()
                if request.transport is not None and not request.transport.is_closing():
                    await stream.write(CHECKPOINT[5:])
                return stream
            return web.Response(body=self.download_body, status=self.download_status, headers=self.download_headers)


        async def cdn(request):
            self.assertNotIn("Authorization", request.headers)
            self.assertNotIn("Cookie", request.headers)
            self.assertNotIn("X-Heiyao-Weight-Delivery", request.headers)
            self.cdn_ranges.append(request.headers.get("Range"))
            if self.cdn_unavailable:
                return web.Response(status=403)
            if request.headers.get("Range") == "bytes=5-":
                return web.Response(status=206, body=CHECKPOINT[5:], headers={
                    "Content-Range": f"bytes 5-{len(CHECKPOINT) - 1}/{len(CHECKPOINT)}",
                })
            return web.Response(body=CHECKPOINT)

        async def files(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer visitor-token")
            is_second_resource = request.match_info["id"] == SECOND_RESOURCE
            on_later_page = self.weight_on_second_page and not request.query.get("cursor")
            weight = {
                "fileId": WEIGHT_ID, "purpose": "lora_weight", "access": "membership",
                "displayName": "second.safetensors" if is_second_resource else FILENAME,
                "modelVersion": "v001", "sizeBytes": 6 if is_second_resource else len(CHECKPOINT),
                "downloadAvailable": True,
            }
            return web.json_response({
                "files": [weight] if self.standalone and not on_later_page else [],
                "nextCursor": "weight+page/2" if on_later_page else None,
                "groups": [], "bundle": {
                "fileId": BUNDLE.rsplit("/", 1)[-1], "purpose": "download_package", "access": "membership",
                "displayName": "release.zip", "sizeBytes": 200, "downloadAvailable": True,
            }})

        async def bundle_ticket(request):
            self.assertEqual(request.headers.get("Authorization"), "Bearer account-token")
            self.bundle_requests += 1
            return web.json_response({"status": "PREPARING"}, status=202)

        app.router.add_post("/v1/device-sessions/register", guest)
        app.router.add_get("/v2/curated-resources/{id}", detail)
        app.router.add_post("/v1/accounts/login", login)
        app.router.add_get("/v1/accounts/download-membership", membership)
        app.router.add_post("/v2/curated-resources/{id}/private-download", ticket)
        app.router.add_get("/v2/curated-resources/{id}/private-download/file", download)
        app.router.add_get("/v2/curated-resources/{id}/download-files", files)
        app.router.add_post(BUNDLE + "/ticket", bundle_ticket)
        app.router.add_post("/v2/curated-resources/{id}/download-files/" + WEIGHT_ID + "/ticket", ticket)
        app.router.add_get("/v2/curated-resources/{id}/download-files/" + WEIGHT_ID + "/file", download)
        app.router.add_get("/mock-signed-cdn", cdn)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        self.addAsyncCleanup(self.site.close)
        listener = web.TCPSite(runner, "127.0.0.1", port=0)
        await listener.start()
        origin = f"http://127.0.0.1:{runner.addresses[0][1]}"
        self.test_cdn_url = origin + "/mock-signed-cdn"
        origin_patch = patch("heiyao_import.SITE", origin)
        origin_patch.start()
        self.addCleanup(origin_patch.stop)

    async def test_direct_download_reuses_the_ticket_connection(self):
        session = await self.site.login("test-account", "local-test-credential")
        await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(len(self.transfer_connections), 2)
        self.assertIs(*self.transfer_connections)
        self.assertEqual(self.ticket_paths, [f"{API}/download-files/{WEIGHT_ID}/ticket"])


    async def test_signed_cdn_resumes_with_range_and_does_not_forward_credentials(self):
        self.download_redirect = "https://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=test_signature"
        partial = self.site.partial_path(hashlib.sha256(CHECKPOINT).hexdigest(), len(CHECKPOINT))
        partial.parent.mkdir()
        partial.write_bytes(CHECKPOINT[:5])
        session = await self.site.login("test-account", "local-test-credential")
        with patch("heiyao_import.signed_cdn_location", return_value=self.test_cdn_url):
            name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.cdn_ranges, ["bytes=5-"])
        self.assertEqual(self.range_headers, ["bytes=5-"])
        self.assertEqual(self.ticket_requests, 1)

    async def test_failed_cdn_resumes_through_official_site_without_another_ticket(self):
        self.download_redirect = "https://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=test_signature"
        self.cdn_unavailable = True
        partial = self.site.partial_path(hashlib.sha256(CHECKPOINT).hexdigest(), len(CHECKPOINT))
        partial.parent.mkdir()
        partial.write_bytes(CHECKPOINT[:5])
        self.resume_after_disconnect = True
        session = await self.site.login("test-account", "local-test-credential")
        with patch("heiyao_import.signed_cdn_location", return_value=self.test_cdn_url):
            name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.cdn_ranges, ["bytes=5-"])
        self.assertEqual(self.range_headers, ["bytes=5-", "bytes=5-"])
        self.assertEqual(self.ticket_requests, 1)

    def test_signed_cdn_only_accepts_signed_https_modelscope_urls(self):
        source = "https://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=test_signature"
        self.assertEqual(str(signed_cdn_location(source)), source)
        for rejected in (
            "http://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=x",
            "https://cdn-lfs-cn-1.modelscope.cn.evil.invalid/weight?auth_key=x",
            "https://someone@cdn-lfs-cn-1.modelscope.cn/weight?auth_key=x",
            "https://cdn-lfs-cn-1.modelscope.cn:8443/weight?auth_key=x",
            "https://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=x#fragment",
            "https://cdn-lfs-cn-1.modelscope.cn/weight?auth_key=x&auth_key=y",
            "https://cdn-lfs-cn-1.modelscope.cn/weight",
        ):
            with self.subTest(rejected=rejected):
                self.assertIsNone(signed_cdn_location(rejected))

    async def test_untrusted_redirect_is_not_followed(self):
        self.download_redirect = self.test_cdn_url
        session = await self.site.login("test-account", "local-test-credential")
        name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.cdn_ranges, [])
        self.assertEqual(self.download_requests, 2)

    async def test_standalone_download_can_find_current_weight_on_later_page(self):
        self.weight_on_second_page = True
        session = await self.site.login("test-account", "local-test-credential")
        name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.ticket_paths, [f"{API}/download-files/{WEIGHT_ID}/ticket"])

    async def test_direct_download_reports_received_bytes_before_the_response_finishes(self):
        self.release_download_remainder = asyncio.Event()
        session = await self.site.login("test-account", "local-test-credential")
        states = []

        def report(phase, received=0, total=None):
            states.append((phase, received, total))
            if phase == "file" and received == 5:
                self.release_download_remainder.set()

        try:
            name, _, reused = await asyncio.wait_for(
                self.site.import_weight(RESOURCE, session, allow_download=True, progress=report), timeout=3,
            )
        finally:
            self.release_download_remainder.set()
        self.assertFalse(reused)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual([item for item in states if item[0] == "file"], [
            ("file", 0, len(CHECKPOINT)), ("file", 5, len(CHECKPOINT)),
            ("file", len(CHECKPOINT), len(CHECKPOINT)),
        ])
        self.assertEqual(states[-1][0], "verify")

    async def test_distinct_downloads_overlap_and_duplicate_reuses_the_file(self):
        self.release_first = asyncio.Event()
        session = await self.site.login("test-account", "local-test-credential")
        first = asyncio.create_task(self.site.get_weight(RESOURCE, session, allow_download=True))
        duplicate = None
        try:
            await asyncio.wait_for(self.first_started.wait(), timeout=3)
            duplicate = asyncio.create_task(self.site.get_weight(RESOURCE, session, allow_download=True))
            try:
                second = await asyncio.wait_for(
                    self.site.get_weight(SECOND_RESOURCE, session, allow_download=True), timeout=3,
                )
            except TimeoutError:
                self.fail("A distinct LoRA could not finish while the first transfer was waiting")
            self.assertEqual((self.root / second[0]).read_bytes(), b"second")
            self.assertFalse(duplicate.done())
        finally:
            self.release_first.set()
            await asyncio.gather(*([first, duplicate] if duplicate else [first]), return_exceptions=True)
        self.assertEqual(first.result()[0], duplicate.result()[0])
        self.assertTrue(duplicate.result()[2])
        self.assertEqual(self.ticket_requests, 2)

    async def test_only_authorized_download_and_reuse_never_requests_ticket_twice(self):
        with self.assertRaises(HeiyaoError) as missing_login:
            await self.site.get_weight(RESOURCE, None, allow_download=True)
        self.assertEqual(missing_login.exception.code, "LOGIN_REQUIRED")
        self.assertEqual(self.ticket_requests, 0)

        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaises(HeiyaoError) as unconfirmed:
            await self.site.get_weight(RESOURCE, session)
        self.assertEqual(unconfirmed.exception.status, 409)
        self.assertEqual(self.ticket_requests, 0)
        name, prompt, reused = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertFalse(reused)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(prompt, "One female character.")

        second_name, _, reused = await self.site.get_weight(RESOURCE, None)
        self.assertEqual(second_name, name)
        self.assertTrue(reused)
        self.assertEqual(self.ticket_requests, 1)

    async def test_versioned_download_preserves_old_weight_and_reuses_new_weight(self):
        old = self.root / "黑曜官网" / RESOURCE / FILENAME
        old.parent.mkdir(parents=True)
        old.write_bytes(b"previous local weight")
        with self.assertRaises(HeiyaoError) as missing_login:
            await self.site.import_weight(RESOURCE, None, allow_download=True, versioned=True)
        self.assertEqual(missing_login.exception.code, "LOGIN_REQUIRED")
        self.assertEqual(self.ticket_requests, 0)
        session = await self.site.login("test-account", "local-test-credential")
        name, resource, reused = await self.site.import_weight(
            RESOURCE, session, allow_download=True, versioned=True,
        )
        self.assertFalse(reused)
        self.assertEqual(resource.destination(self.root, versioned=True), self.root / name)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(old.read_bytes(), b"previous local weight")
        second_name, _, reused = await self.site.import_weight(RESOURCE, None, versioned=True)
        self.assertEqual(second_name, name)
        self.assertTrue(reused)
        self.assertEqual(self.ticket_requests, 1)

    async def test_bad_digest_leaves_no_model_or_partial_file(self):
        self.download_body = b"X" * len(CHECKPOINT)
        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaises(HeiyaoError) as error:
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertIn("SHA-256", str(error.exception))
        self.assertEqual(list(self.root.rglob("*.safetensors")), [])
        self.assertEqual(list(self.root.rglob("*.part")), [])

    async def test_compressed_response_uses_decoded_weight_size(self):
        self.download_body = gzip.compress(CHECKPOINT)
        self.download_headers = {"Content-Encoding": "gzip"}
        session = await self.site.login("test-account", "local-test-credential")
        name, _, reused = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertFalse(reused)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.ticket_requests, 1)
        self.assertEqual(self.bundle_requests, 0)

    async def test_zip_only_uses_no_ticket_and_reports_missing_standalone_weight(self):
        self.standalone = False
        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaises(HeiyaoError) as error:
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(error.exception.code, "STANDALONE_WEIGHT_UNAVAILABLE")
        self.assertFalse((await self.site.detail(RESOURCE))["available"])
        self.assertEqual(self.ticket_requests, 0)
        self.assertEqual(self.bundle_requests, 0)

    async def test_zip_response_to_weight_ticket_is_rejected_without_bundle_request(self):
        self.download_headers = {"Content-Type": "application/zip"}
        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaisesRegex(HeiyaoError, "登记权重"):
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(self.bundle_requests, 0)
        self.assertEqual(list(self.root.rglob("*.safetensors")), [])
        self.assertEqual(list(self.root.rglob("*.part")), [])


    async def test_interrupted_transfer_uses_same_ticket(self):
        session = await self.site.login("test-account", "local-test-credential")
        self.download_status = 503
        with self.assertRaises(HeiyaoError):
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.download_status = 200
        await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(self.ticket_requests, 1)

    async def test_restart_preserves_partial_file_and_reuses_ticket_with_range(self):
        self.disconnect_first = True
        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaisesRegex(HeiyaoError, "保留进度|重试续传"):
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        partials = list((self.site.data_dir / "download-parts").glob("*.part"))
        self.assertEqual([path.read_bytes() for path in partials], [CHECKPOINT[:5]])
        self.assertEqual(self.range_headers, [None, "bytes=5-", "bytes=5-"])
        self.assertEqual(list(self.root.rglob("*.safetensors")), [])
        await self.site.close()
        self.resume_after_disconnect = True
        restarted = Site(self.root, self.site.data_dir)
        self.addAsyncCleanup(restarted.close)
        session = await restarted.login("test-account", "local-test-credential")
        name, _, reused = await restarted.get_weight(RESOURCE, session, allow_download=True)
        self.assertFalse(reused)
        self.assertEqual(name, "黑曜LoRa/" + FILENAME)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)
        self.assertEqual(self.range_headers[-1], "bytes=5-")
        self.assertEqual(self.ticket_requests, 1)
        self.assertFalse(partials[0].exists())

    async def test_pause_and_resume_same_process_uses_retained_bytes_and_same_ticket(self):
        session = await self.site.login("test-account", "local-test-credential")
        reached_prefix = asyncio.Event()
        release = self.release_download_remainder = asyncio.Event()

        def report(phase, received=0, total=None):
            if phase == "file" and received == 5:
                reached_prefix.set()

        pending = asyncio.create_task(self.site.import_weight(RESOURCE, session, allow_download=True, progress=report))
        await asyncio.wait_for(reached_prefix.wait(), 3)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        resource = await self.site.resource(RESOURCE)
        partial = self.site.partial_path(resource.sha256, resource.size)
        self.assertEqual(partial.read_bytes(), CHECKPOINT[:5])
        self.release_download_remainder = None
        self.resume_after_disconnect = True
        release.set()
        name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(self.range_headers, [None, "bytes=5-"])
        self.assertEqual(self.ticket_requests, 1)
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)

    async def test_full_response_restarts_a_partial_without_appending_duplicate_bytes(self):
        resource = await self.site.resource(RESOURCE)
        partial = self.site.partial_path(resource.sha256, resource.size)
        partial.parent.mkdir()
        partial.write_bytes(CHECKPOINT[:5])
        session = await self.site.login("test-account", "local-test-credential")
        name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(self.range_headers, ["bytes=5-"])
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)

    async def test_wrong_content_range_preserves_valid_prefix_and_does_not_publish_weight(self):
        resource = await self.site.resource(RESOURCE)
        partial = self.site.partial_path(resource.sha256, resource.size)
        partial.parent.mkdir()
        partial.write_bytes(CHECKPOINT[:5])
        self.download_status = 206
        self.download_body = CHECKPOINT[3:]
        self.download_headers = {"Content-Range": f"bytes 3-{len(CHECKPOINT) - 1}/{len(CHECKPOINT)}"}
        session = await self.site.login("test-account", "local-test-credential")
        with self.assertRaisesRegex(HeiyaoError, "续传范围"):
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(partial.read_bytes(), CHECKPOINT[:5])
        self.assertFalse((self.root / "黑曜LoRa" / FILENAME).exists())

    async def test_flat_destination_preserves_a_same_name_different_weight(self):
        original = self.root / "黑曜LoRa" / FILENAME
        original.parent.mkdir()
        original.write_bytes(b"original")
        session = await self.site.login("test-account", "local-test-credential")
        name, _, _ = await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(Path(name).parent.as_posix(), "黑曜LoRa")
        self.assertNotEqual(Path(name).name, FILENAME)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual((self.root / name).read_bytes(), CHECKPOINT)

    async def test_ambiguous_ticket_failure_needs_explicit_renewal(self):
        session = await self.site.login("test-account", "local-test-credential")
        self.ticket_status = 503
        with self.assertRaises(HeiyaoError):
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.ticket_status = 200
        self.ticket_error = "SITE_BUSY"
        self.download_requests = 0
        with self.assertRaises(HeiyaoError) as retry:
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(retry.exception.code, "NEW_TICKET_REQUIRED")
        self.assertEqual(self.ticket_requests, 1)
        await self.site.get_weight(RESOURCE, session, allow_download=True, renew_ticket=True)
        self.assertEqual(self.ticket_requests, 2)

    async def test_unusable_file_ticket_requires_explicit_new_request(self):
        session = await self.site.login("test-account", "local-test-credential")
        self.download_status = 403
        with self.assertRaises(HeiyaoError) as failed:
            await self.site.get_weight(RESOURCE, session, allow_download=True)
        self.assertEqual(failed.exception.code, "NEW_TICKET_REQUIRED")
        self.assertEqual(self.ticket_requests, 1)

    async def test_quota_is_read_from_account_before_any_ticket(self):
        session = await self.site.login("test-account", "local-test-credential")
        state = await self.site.membership(session)
        self.assertEqual((state["tier"], state["used"], state["remaining"]), ("QUARTERLY", 4, 1))
        self.assertEqual(self.ticket_requests, 0)

    async def test_official_membership_and_quota_refusals_never_fetch_bytes(self):
        session = await self.site.login("test-account", "local-test-credential")
        self.ticket_status = 403
        for code in ("DOWNLOAD_MEMBERSHIP_REQUIRED", "DOWNLOAD_QUOTA_EXHAUSTED"):
            self.ticket_error = code
            with self.assertRaises(HeiyaoError) as denial:
                await self.site.get_weight(RESOURCE, session, allow_download=True)
            self.assertEqual(denial.exception.code, code)
        self.assertEqual(self.download_requests, 0)
        self.assertEqual(list(self.root.rglob("*.safetensors")), [])
