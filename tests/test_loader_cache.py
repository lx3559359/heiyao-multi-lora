import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web


def load_plugin(root):
    # Keep file resolution, settings and routes real. Only ComfyUI host services
    # are substituted so these checks can run without torch or a GPU.
    comfy = ModuleType("comfy")
    comfy.sd = SimpleNamespace(load_lora_for_models=lambda: None)
    comfy.utils = SimpleNamespace(load_torch_file=lambda: None)
    paths = SimpleNamespace(
        __file__=str(root / "folder_paths.py"),
        supported_pt_extensions={".safetensors"},
        get_system_user_directory=lambda name: root / "user" / name,
    )
    host = SimpleNamespace(app=web.Application(), routes=web.RouteTableDef())
    server = SimpleNamespace(PromptServer=SimpleNamespace(instance=host))
    source = Path(__file__).resolve().parents[1] / "__init__.py"
    spec = importlib.util.spec_from_file_location("loader_under_test", source)
    plugin = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        spec.name: plugin, "comfy": comfy, "comfy.sd": comfy.sd,
        "comfy.utils": comfy.utils, "folder_paths": paths, "server": server,
    }):
        spec.loader.exec_module(plugin)
    return plugin


class LoaderCacheTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.weight = root / "models" / "loras" / "example.safetensors"
        self.weight.parent.mkdir(parents=True)
        self.loader = load_plugin(root).PersonalLoRALoader

    def signature(self, **slot):
        row = {"name": self.weight.name, "enabled": True, **slot}
        return self.loader.IS_CHANGED(slots=json.dumps([row]))

    def test_same_name_atomic_replacement_changes_signature(self):
        self.weight.write_bytes(b"old")
        original = self.weight.stat()
        initial = self.signature()
        self.assertEqual(initial, self.signature())
        replacement = self.weight.with_name("replacement.safetensors")
        replacement.write_bytes(b"new")
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(self.weight)
        self.assertNotEqual(initial, self.signature())

    def test_deleting_or_restoring_an_active_weight_changes_signature(self):
        self.weight.write_bytes(b"model")
        present = self.signature()
        self.weight.unlink()
        missing = self.signature()
        self.assertNotEqual(present, missing)
        self.assertEqual(missing, self.signature())
        self.weight.write_bytes(b"restored")
        self.assertNotEqual(missing, self.signature())

    def test_ignored_weights_do_not_invalidate_the_node(self):
        for slot in ({"enabled": False}, {"strength": 0}):
            with self.subTest(slot=slot):
                before = self.signature(**slot)
                self.weight.write_bytes(b"new")
                self.assertEqual(before, self.signature(**slot))
                self.weight.unlink()


class LoaderRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_download_job_is_idempotent_and_reports_a_result_after_the_post_finishes(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        plugin = load_plugin(root)
        plugin.LORA_ROOT.mkdir(parents=True)
        name = "downloaded.safetensors"
        (plugin.LORA_ROOT / name).touch()
        gate = asyncio.Event()
        calls = []

        class Site:
            def __init__(self, *args, **kwargs):
                pass

            async def close(self, app):
                pass

            async def import_weight(self, resource_id, handle, **kwargs):
                calls.append(resource_id)
                kwargs["progress"]("resume", 5, 10)
                await gate.wait()
                resource = SimpleNamespace(prompt="Official short", head_prompt="")
                return name, resource, False

        job_id = "11111111-1111-1111-1111-111111111111"
        async def body():
            return {"jobId": job_id, "operation": "import", "args": {"id": "known", "download": True}}

        request = SimpleNamespace(json=body, method="POST", remote="127.0.0.1", host="localhost",
                                  scheme="http", headers={"Origin": "http://localhost"}, match_info={"job_id": job_id})
        app, routes = web.Application(), web.RouteTableDef()
        with patch.dict(plugin.register_website_routes.__globals__, {"Site": Site}):
            plugin.register_website_routes(app, routes, plugin.PACKAGE, plugin.STATE, plugin.LIBRARY,
                                           plugin.HEAD_LIBRARY, plugin.LORA_ROOT, plugin.LORA_EXTENSIONS,
                                           plugin.WEBSITE_TRIGGERS)
        start = next(r.handler for r in routes if r.method == "POST" and r.path.endswith("/downloads"))
        progress = next(r.handler for r in routes if r.path.endswith("/downloads/{job_id}"))
        self.assertEqual(json.loads((await start(request)).text)["phase"], "prepare")
        await asyncio.sleep(0)
        self.assertEqual(json.loads((await start(request)).text)["received"], 5)
        self.assertEqual(calls, ["known"])
        gate.set()
        await asyncio.sleep(0)
        response = json.loads((await progress(request)).text)
        self.assertEqual(response["phase"], "done")
        self.assertEqual(response["receipt"]["name"], name)

    async def test_trigger_sync_updates_same_weight_and_preserves_user_text(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        plugin = load_plugin(root)
        weight = plugin.LORA_ROOT / "renamed.safetensors"
        weight.parent.mkdir(parents=True)
        weight.write_bytes(b"verified")
        plugin.LIBRARY.save(weight.name, "My short")
        resource = SimpleNamespace(sha256="a" * 64, size=8, version="v002",
                                   prompt="Website short", head_prompt="Website head")
        signature = tuple(plugin.WEBSITE_TRIGGERS.signature(weight.name))
        card = {"id": "release", "sha256": resource.sha256, "bytes": resource.size,
                "version": resource.version, "local_names": [weight.name]}

        async def compare():
            return {"matched": [card]}

        async def read(_):
            return resource

        site = SimpleNamespace(compare_library=compare, resource=read,
                               local_fingerprints={weight.name: (signature, resource.sha256)})
        sync = plugin.WEBSITE_TRIGGERS.sync
        self.assertEqual((await sync(site, plugin.LIBRARY, plugin.HEAD_LIBRARY))["updated"], 1)
        self.assertEqual(plugin.LIBRARY.read()[weight.name], "My short")
        self.assertEqual(plugin.HEAD_LIBRARY.read()[weight.name], "Website head")
        self.assertEqual((await sync(site, plugin.LIBRARY, plugin.HEAD_LIBRARY))["updated"], 0)

        resource.sha256 = "b" * 64
        resource.head_prompt = "Different weight"
        self.assertEqual((await sync(site, plugin.LIBRARY, plugin.HEAD_LIBRARY))["updated"], 0)
        self.assertEqual(plugin.HEAD_LIBRARY.read()[weight.name], "Website head")

        weight.write_bytes(b"changed contents")
        self.assertNotIn(weight.name, plugin.HEAD_LIBRARY.read())
        self.assertEqual(plugin.LIBRARY.read()[weight.name], "My short")

    async def test_preview_reports_which_active_slots_fell_back(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        plugin = load_plugin(root)
        common = {"name": "example.safetensors", "enabled": True, "inject": True, "prompt_mode": "head"}
        rows = [
            {**common, "overrides": {"example.safetensors": "Workflow short"}},
            {**common, "head_overrides": {"example.safetensors": ""}},
            {**common, "enabled": False},
            {**common, "inject": False},
        ]

        async def body():
            return {"slots": json.dumps(rows), "scene": "Scene"}

        response = await plugin.preview(SimpleNamespace(json=body))
        self.assertEqual(json.loads(response.text), {
            "positive_prompt": "Workflow short\n\nScene", "head_fallback_slots": [1],
        })

    async def test_legacy_copied_heads_fall_back_but_saved_head_choices_are_preserved(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        filenames = ["copied.safetensors", "custom.safetensors", "empty.safetensors"]
        state = root / "user" / "personal_lora"
        state.mkdir(parents=True)
        (state / "triggers.json").write_text(json.dumps({filenames[0]: "Official short"}), encoding="utf-8")
        (state / "head_triggers.json").write_text(json.dumps(dict(zip(
            filenames, ["Official short", "Legacy custom head", ""], strict=True,
        ))), encoding="utf-8")
        plugin = load_plugin(root)
        rows = [{"name": name, "enabled": True, "inject": True, "prompt_mode": "head",
                 "overrides": {name: "Workflow short"}} for name in filenames]

        async def body():
            return {"slots": json.dumps(rows), "scene": "Scene"}

        response = await plugin.preview(SimpleNamespace(json=body))
        self.assertEqual(json.loads(response.text), {
            "positive_prompt": "Workflow short\n\nLegacy custom head\n\nScene", "head_fallback_slots": [1],
        })
        plugin.LIBRARY.save(filenames[0], "Edited default short")
        reloaded = load_plugin(root)
        response = await reloaded.preview(SimpleNamespace(json=body))
        self.assertEqual(json.loads(response.text)["head_fallback_slots"], [1])
        plugin.HEAD_LIBRARY.save(filenames[0], "Official short")
        reloaded = load_plugin(root)
        response = await reloaded.preview(SimpleNamespace(json=body))
        self.assertEqual(json.loads(response.text), {
            "positive_prompt": "Official short\n\nLegacy custom head\n\nScene", "head_fallback_slots": [],
        })

    async def test_switching_official_weights_preserves_only_custom_head_text(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "user" / "personal_lora"
        state.mkdir(parents=True)
        (state / "triggers.json").write_text('{"old.safetensors": "Official short"}', encoding="utf-8")
        (state / "head_triggers.json").write_text('{"old.safetensors": "Official short"}', encoding="utf-8")
        plugin = load_plugin(root)
        plugin.LORA_ROOT.mkdir(parents=True)
        (plugin.LORA_ROOT / "new.safetensors").touch()
        resource = SimpleNamespace(prompt="Official short", head_prompt="")

        class Site:
            index = {"previous": {"version": "v001"}}

            def __init__(self, *args, **kwargs):
                pass

            async def close(self, app):
                pass

            async def resource(self, resource_id):
                return resource

            async def import_weight(self, *args, **kwargs):
                return "new.safetensors", SimpleNamespace(prompt="New short", head_prompt="New head"), False

        async def inspect_slot(site, name, path):
            return {"state": "update", "latest": {"available": True, "id": "latest"},
                    "current": {"id": "previous", "name": name, "version": "v001"}}

        async def body():
            return {"id": "latest", "name": "old.safetensors", "switch": True}

        app, routes = web.Application(), web.RouteTableDef()
        with patch.dict(plugin.register_website_routes.__globals__, {"Site": Site, "inspect_slot": inspect_slot}):
            plugin.register_website_routes(app, routes, plugin.PACKAGE, plugin.STATE, plugin.LIBRARY,
                                           plugin.HEAD_LIBRARY, plugin.LORA_ROOT, plugin.LORA_EXTENSIONS,
                                           plugin.WEBSITE_TRIGGERS)
            update = next(route.handler for route in routes if route.method == "POST"
                          and route.path == "/personal-lora/site/update")
            request = SimpleNamespace(json=body, content_type="application/json", method="POST",
                                      remote="127.0.0.1", host="localhost", scheme="http",
                                      headers={"Origin": "http://localhost"})
            response = await update(request)
            self.assertEqual(json.loads(response.text)["custom"]["head"], None)
            Site.index = {}
            response = await update(request)
            self.assertEqual(json.loads(response.text)["custom"]["head"], None)
            plugin.HEAD_LIBRARY.save("old.safetensors", "My custom head")
            response = await update(request)
            self.assertEqual(json.loads(response.text)["custom"]["head"], "My custom head")
