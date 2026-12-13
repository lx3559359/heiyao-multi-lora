import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heiyao_import import HeiyaoError


class CivitaiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd() / "temp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "loras"
        self.data = Path(self.temp.name) / "state"
        self.payload = b"a verified weight"
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.model_file = {
            "id": 13, "name": "style.safetensors", "type": "Model", "primary": True,
            "hashes": {"SHA256": self.digest}, "sizeKB": len(self.payload) / 1024,
        }
        self.version = {
            "id": 11, "name": "v1", "baseModel": "SDXL 1.0", "model": {"type": "LORA", "name": "Style"},
            "trainedWords": ["in ink"], "files": [self.model_file],
            "images": [
                {"url": "https://image.civitai.com/a/b/original=true/1.jpeg", "nsfwLevel": 1},
                {"url": "https://image.civitai.com/a/c/original=true/2.jpeg", "nsfwLevel": 8},
            ],
        }
        self.download_status = 200
        self.download_authorization = []
        self.search_models = [{
            "id": 7, "type": "LORA", "name": "Style", "creator": {"username": "artist"},
            "modelVersions": [self.version],
        }]
        self.access = {}
        self.access_reads = []
        upstream = web.Application()

        async def search(request):
            self.assertEqual((request.query["types"], request.query["query"], request.query["baseModels"]),
                             ("LORA", "ink", "SDXL 1.0"))
            self.assertEqual(request.query.get("nsfw"), "false")
            return web.json_response({"items": self.search_models, "metadata": {"nextCursor": "more"}})

        async def model(_request):
            return web.json_response({"id": 7, "type": "LORA", "name": "Style", "modelVersions": [
                self.version, {"id": 9, "name": "older", "baseModel": "SD 1.5"},
            ]})

        async def version(_request):
            return web.json_response(self.version)

        async def access(request):
            self.assertNotIn("Authorization", request.headers)
            lookup = (int(request.match_info["version"]), int(request.query["modelFileId"]))
            self.access_reads.append(lookup)
            if lookup not in self.access:
                return web.json_response({}, status=503)
            return web.json_response({
                "downloadUrls": ["https://civitai.red/api/download/models/11"],
                "availability": "Public",
                **self.access[lookup],
            })

        async def download(request):
            self.assertEqual(request.query["fileId"], "13")
            self.download_authorization.append(request.headers.get("Authorization"))
            return web.Response(status=self.download_status, body=self.payload,
                                content_type="application/octet-stream")

        upstream.router.add_get("/api/v1/models", search)
        upstream.router.add_get("/api/v1/models/7", model)
        upstream.router.add_get("/api/v1/model-versions/11", version)
        upstream.router.add_get("/api/v1/model-versions/mini/{version}", access)
        upstream.router.add_get("/api/download/models/11", download)
        self.server = TestServer(upstream)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        try:
            from civitai import Civitai
        except ModuleNotFoundError as error:
            self.fail(f"Civitai provider is missing: {error}")
        self.provider = Civitai(self.root, self.data, origin=str(self.server.make_url("/")).rstrip("/"))
        self.addAsyncCleanup(self.provider.close)

    async def test_civitai_requires_explicit_session_authorization(self):
        from civitai import Civitai

        with patch.dict("os.environ", {"CIVITAI_TOKEN": "environment-test-key"}):
            provider = Civitai(self.root, self.data)

        self.assertEqual(provider.token, "")
        provider.authorize("session-test-key")
        self.assertEqual(provider.token, "session-test-key")

    async def test_lora_search_retains_cover_base_and_cursor(self):
        result = await self.provider.search("ink", "SDXL 1.0", "", False)
        self.assertEqual(result["cursor"], "more")
        self.assertEqual(result["items"][0], {
            "id": 7, "title": "Style", "author": "artist", "base": "SDXL 1.0",
            "poster": "https://image.civitai.com/a/b/width=384/1.jpeg",
        })
        self.assertEqual(self.access_reads, [])

    async def test_anonymous_search_keeps_models_with_a_public_version_for_selected_base(self):
        self.search_models[0]["modelVersions"].append({
            **self.version, "id": 12, "files": [{**self.model_file, "id": 14}],
        })
        self.search_models.extend([
            {"id": 8, "type": "LORA", "name": "Restricted", "modelVersions": [self.version]},
            {"id": 9, "type": "LORA", "name": "Wrong base", "modelVersions": [{
                **self.version, "id": 12, "baseModel": "SD 1.5", "files": [{**self.model_file, "id": 14}],
            }]},
            {"id": 10, "type": "LORA", "name": "Unconfirmed", "modelVersions": [{
                **self.version, "id": 15, "files": [{**self.model_file, "id": 17}],
            }]},
        ])
        self.access = {
            (11, 13): {"requireAuth": True, "checkPermission": False},
            (12, 14): {"requireAuth": False, "checkPermission": False},
        }
        result = await self.provider.search("ink", "SDXL 1.0", "", False, anonymous_only=True)
        self.assertEqual([(item["id"], item["anonymousVersion"]) for item in result["items"]], [(7, 12)])
        self.assertEqual(result["cursor"], "more")

    async def test_version_markers_use_anonymous_metadata_even_with_api_key_configured(self):
        self.provider.authorize("configured-key")
        self.access = {
            (11, 13): {"requireAuth": False, "checkPermission": False},
            (12, 14): {"requireAuth": True, "checkPermission": False},
            (13, 15): {"requireAuth": True, "checkPermission": True},
            (14, 16): {"checkPermission": False},
        }
        self.assertEqual(await self.provider.download_access(11, 13), "public")
        self.assertEqual(await self.provider.download_access(12, 14), "key")
        self.assertEqual(await self.provider.download_access(13, 15), "restricted")
        self.assertEqual(await self.provider.download_access(14, 16), "unknown")
        self.assertEqual(await self.provider.download_access(15, 17), "unknown")
        self.assertEqual(await self.provider.download_access(11, 13), "public")
        self.assertEqual(self.access_reads.count((11, 13)), 1)
        await self.provider.download(11, self.digest)
        self.assertEqual(self.download_authorization, [None])

    async def test_permission_headers_can_confirm_key_when_metadata_is_unavailable(self):
        self.provider.authorize("configured-key")
        self.download_status = 401
        self.assertEqual(await self.provider.download_access(11, 13), "key")
        self.assertEqual(self.download_authorization, [None])

    async def test_details_keep_images_and_weights_on_their_own_versions(self):
        result = await self.provider.detail(7, False)
        current, older = result["versions"]
        self.assertEqual(current["images"], ["https://image.civitai.com/a/b/width=900/1.jpeg"])
        self.assertEqual(current["sha256"], self.digest)
        self.assertEqual((older["id"], older["images"], older["file"]), (9, [], None))

    async def test_selected_version_is_verified_and_reused(self):
        result = await self.provider.download(11, self.digest)
        self.assertEqual(result["name"], "Civitai/11-13/style.safetensors")
        self.assertEqual(result["prompt"], "in ink")
        self.assertEqual((self.root / result["name"]).read_bytes(), self.payload)
        self.download_status = 401
        self.assertTrue((await self.provider.download(11, self.digest))["reused"])

    async def test_invalid_checksum_never_appears_in_lora_catalog(self):
        self.model_file["hashes"]["SHA256"] = "a" * 64
        with self.assertRaises(HeiyaoError) as failure:
            await self.provider.download(11, "a" * 64)
        self.assertEqual(failure.exception.code, "DOWNLOAD_CHECKSUM")
        self.assertEqual(list(self.root.glob("**/*.safetensors")), [])

    async def test_requires_credentials_for_gated_download(self):
        self.download_status = 401
        with self.assertRaises(HeiyaoError) as failure:
            await self.provider.download(11, self.digest)
        self.assertEqual(failure.exception.code, "CIVITAI_AUTH_REQUIRED")

    async def test_selected_file_cannot_silently_change_after_preview(self):
        with self.assertRaises(HeiyaoError) as failure:
            await self.provider.download(11, "a" * 64)
        self.assertEqual(failure.exception.code, "CIVITAI_VERSION_CHANGED")
        self.assertEqual(list(self.root.glob("**/*.safetensors")), [])
