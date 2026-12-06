"""Keep verified website defaults separate from the user's prompt overrides."""
import asyncio
from pathlib import Path
from threading import RLock

from .heiyao_import import HeiyaoError, fingerprint
from .prompt_stack import Library


class WebsiteTriggers:
    def __init__(self, path, resolve):
        self.data = Library(Path(path), {})
        self.resolve = resolve
        self.lock = RLock()

    def signature(self, name):
        path = self.resolve(name)
        if path is not None:
            try:
                return list(fingerprint(path.stat()))
            except OSError:
                pass
        return None

    def defaults(self, mode):
        with self.lock:
            records = self.data.read()
        return {name: record[mode] for name, record in records.items()
                if mode in record and record["signature"] == self.signature(name)}

    def record(self, name, resource, signature):
        if (resource.prompt is None and not resource.head_prompt
                or signature is None or self.signature(name) != signature):
            return None
        entry = {"signature": signature}
        if resource.prompt is not None:
            entry["short"] = resource.prompt
        if resource.head_prompt:
            entry["head"] = resource.head_prompt
        return entry

    def save(self, updates):
        if not updates:
            return 0
        with self.lock:
            records = self.data.read()
            changed = {name: entry for name, entry in updates.items()
                       if entry != records.get(name) and entry["signature"] == self.signature(name)}
            if changed:
                self.data._write_user(records | changed)
            return len(changed)

    async def sync(self, site, library, head_library):
        comparison = await site.compare_library()
        scanned = site.local_fingerprints
        limit = asyncio.Semaphore(4)

        async def read_release(card):
            try:
                async with limit:
                    resource = await site.resource(card["id"])
                pinned = (card["sha256"], card["bytes"], card["version"])
                if ((resource.sha256, resource.size, resource.version) == pinned
                        and (resource.prompt is not None or resource.head_prompt)):
                    return resource
            except HeiyaoError:
                pass
            return None

        cards = comparison["matched"]
        values = await asyncio.gather(*(read_release(card) for card in cards))
        candidates = {}
        errors = 0
        blocked = set()
        for card, resource in zip(cards, values):
            if resource is None:
                errors += 1
                blocked.update(card["local_names"])
                continue
            for name in card["local_names"]:
                signature, digest = scanned.get(name, (None, None))
                if digest != resource.sha256:
                    continue
                entry = self.record(name, resource, list(signature))
                if entry is not None:
                    if name in candidates and candidates[name] != entry:
                        blocked.add(name)
                    candidates[name] = entry
        updates = {name: entry for name, entry in candidates.items() if name not in blocked}
        short_custom = library.user_names()
        head_custom = head_library.user_names()
        protected = sum(name in short_custom or name in head_custom for name in updates)
        return {"matched": len(updates), "updated": self.save(updates), "protected": protected,
                "unavailable": errors, "skipped": len(blocked)}
