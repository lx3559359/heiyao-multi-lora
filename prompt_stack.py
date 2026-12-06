"""Prompt composition and persistent defaults for Personal LoRA Loader."""
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock


def lora_key(name):
    if not isinstance(name, str):
        raise ValueError("LoRA 路径必须是字符串")
    path = name.replace("\\", "/")
    if path in ("", "None"):
        return ""
    if ":" in path or "\0" in path or any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError(f"无效的 LoRA 相对路径：{name}")
    return path


def text_field(value):
    if not isinstance(value, str):
        raise ValueError("触发提示词必须是字符串")
    return value.strip()


@dataclass(frozen=True)
class Slot:
    name: str
    enabled: bool
    strength: float
    inject: bool
    overrides: dict
    prompt_mode: str = "short"
    head_overrides: dict = field(default_factory=dict)

    @property
    def active(self):
        return bool(self.name and self.enabled and self.strength != 0)

    def uses_short_fallback(self, head_defaults):
        return self.prompt_mode == "head" and self.name not in self.head_overrides and self.name not in head_defaults

    def trigger(self, defaults, head_defaults):
        if self.prompt_mode == "head" and not self.uses_short_fallback(head_defaults):
            return self.head_overrides.get(self.name, head_defaults.get(self.name, ""))
        return self.overrides.get(self.name, defaults.get(self.name, ""))


def decode_slots(payload):
    rows = json.loads(payload)
    if not isinstance(rows, list):
        raise ValueError("LoRA 槽必须是 JSON 数组")
    slots = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index + 1} 槽必须是 JSON 对象")
        strength = row.get("strength", 0.9)
        if (type(strength) not in (int, float) or not -100 <= strength <= 100
                or not math.isfinite(strength)):
            raise ValueError(f"第 {index + 1} 槽的权重必须介于 -100 和 100")
        enabled = row.get("enabled", False)
        inject = row.get("inject", index == 1)
        if type(enabled) is not bool or type(inject) is not bool:
            raise ValueError(f"第 {index + 1} 槽的开关必须是布尔值")
        overrides = row.get("overrides", {})
        head_overrides = row.get("head_overrides", {})
        if not isinstance(overrides, dict) or not isinstance(head_overrides, dict):
            raise ValueError(f"第 {index + 1} 槽的工作流触发词必须是 JSON 对象")
        mode = row.get("prompt_mode", "short")
        if mode not in ("short", "head"):
            raise ValueError(f"第 {index + 1} 槽的触发词档位无效")
        slots.append(Slot(
            lora_key(row.get("name", "")), enabled, strength, inject,
            {lora_key(key): text_field(value) for key, value in overrides.items()},
            mode, {lora_key(key): text_field(value) for key, value in head_overrides.items()},
        ))
    return slots


def compose(slots, scene, defaults, head_defaults=None):
    scene = scene.strip()
    sections = {}
    head_defaults = head_defaults or {}
    for slot in slots:
        if slot.active and slot.inject:
            trigger = slot.trigger(defaults, head_defaults).strip()
            if trigger:
                sections[trigger] = None
    if scene:
        sections[scene] = None
    return "\n\n".join(sections)


def head_fallback_slots(slots, head_defaults):
    return [index for index, slot in enumerate(slots, 1)
            if slot.active and slot.inject and slot.uses_short_fallback(head_defaults)]


class Library:
    def __init__(self, path, examples, website=None):
        self.path = Path(path)
        self.examples = examples
        self.website = website
        self.lock = RLock()

    def _read_user(self):
        try:
            with self.path.open(encoding="utf-8-sig") as stream:
                return json.load(stream)
        except FileNotFoundError:
            return {}

    def read(self):
        with self.lock:
            return self.defaults() | self._read_user()

    def defaults(self):
        return self.examples | (self.website() if self.website else {})

    def user_names(self):
        with self.lock:
            return set(self._read_user())

    def custom(self, name, official=None):
        with self.lock:
            value = self._read_user().get(name)
            if value is not None and value not in (self.defaults().get(name), official):
                return value
        return None

    def save(self, name, prompt):
        key = lora_key(name)
        if not key:
            raise ValueError("请先选择一个 LoRA")
        prompt = text_field(prompt)
        with self.lock:
            records = self._read_user()
            records[key] = prompt
            self._write_user(records)
            return self.defaults() | records

    def _write_user(self, records, *, only_if_missing=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                prefix="lora-triggers-", suffix=".tmp", delete=False) as stream:
            pending = Path(stream.name)
            try:
                json.dump(records, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            except BaseException:
                stream.close()
                pending.unlink(missing_ok=True)
                raise
        try:
            if not only_if_missing or not self.path.exists():
                pending.replace(self.path)
        finally:
            pending.unlink(missing_ok=True)


def prepare_head_library(state, examples, short_library, website=None):
    library = Library(state / "head_presets.json", examples, website)
    legacy = Library(state / "head_triggers.json", {})
    if legacy.path.is_file() and not library.path.exists():
        # The old importer saved a copy of the short default when no head text existed.
        short = short_library.read()
        records = {name: text for name, text in legacy.read().items() if text == "" or text != short.get(name)}
        library._write_user(records, only_if_missing=True)
    return library
