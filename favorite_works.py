"""Persist the website work names saved by the local user."""
import json

from .heiyao_import import HeiyaoError
from .transfer_storage import write_receipts


class FavoriteWorks:
    def __init__(self, path):
        self.path = path

    def read(self):
        try:
            items = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []
        return sorted({name for name in items if isinstance(name, str)}) if isinstance(items, list) else []

    def set(self, name, favorited):
        if (not isinstance(name, str) or not 0 < len(name.strip()) <= 50
                or name.strip() == "未注明" or any(ord(char) < 32 for char in name)
                or type(favorited) is not bool):
            raise HeiyaoError("请选择有作品名称的官网条目")
        name = name.strip()
        works = set(self.read())
        if favorited:
            works.add(name)
        else:
            works.discard(name)
        result = sorted(works)
        write_receipts(self.path, result)
        return result
