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
                                           plugin.HEAD_LIBRARY, plugin.LORA_ROOT, plugin.LORA_EXTENSIONS)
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
