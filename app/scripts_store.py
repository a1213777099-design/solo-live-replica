"""Script library: folders -> items -> text, plus reader segmentation."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from uuid import uuid4

SEGMENT_PATTERN = re.compile(r"[，,、；;\n]+")

SEED_FOLDERS = [
    {
        "name": "开场",
        "items": [
            {
                "title": "开场问候",
                "text": "各位朋友晚上好，欢迎来到直播间。今天给大家带来的是本季新品，先别急着划走，后面还有福利。",
            }
        ],
    },
    {
        "name": "产品介绍",
        "items": [
            {
                "title": "卖点讲解",
                "text": "这款面料是冰丝混纺，摸起来特别凉快。版型是宽松直筒，不挑身材。清洗的时候直接机洗就可以，不容易变形。",
            }
        ],
    },
    {
        "name": "促单收尾",
        "items": [
            {
                "title": "下单引导",
                "text": "喜欢的朋友点左下角小黄车，今天下单有直播间专属价。拍下之后备注直播间，还会送一份小礼物。",
            },
            {
                "title": "下播预告",
                "text": "感谢大家今天的陪伴，我们明天同一时间再见。",
            },
        ],
    },
]


def split_segments(text: str) -> list[str]:
    return [part.strip() for part in SEGMENT_PATTERN.split(text or "") if part.strip()]


class ScriptsStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.folders: list[dict] = []
        self.load()

    def load(self) -> None:
        if self.path.is_file():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                folders = payload.get("folders")
                if isinstance(folders, list):
                    self.folders = folders
                    return
            except Exception:
                pass
        self.folders = [
            {
                "id": uuid4().hex[:12],
                "name": folder["name"],
                "items": [
                    {
                        "id": uuid4().hex[:12],
                        "title": item["title"],
                        "text": item["text"],
                        "created_at": time.time(),
                        "updated_at": time.time(),
                    }
                    for item in folder["items"]
                ],
            }
            for folder in SEED_FOLDERS
        ]
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"folders": self.folders}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def summary(self) -> list[dict]:
        return [
            {
                "id": folder["id"],
                "name": folder["name"],
                "item_count": len(folder.get("items", [])),
            }
            for folder in self.folders
        ]

    def get_folder(self, folder_id: str) -> dict | None:
        return next((folder for folder in self.folders if folder["id"] == folder_id), None)

    def find_item(self, folder_id: str, item_id: str) -> dict | None:
        folder = self.get_folder(folder_id)
        if folder is None:
            return None
        return next((item for item in folder.get("items", []) if item["id"] == item_id), None)

    def create_folder(self, name: str) -> dict:
        folder = {"id": uuid4().hex[:12], "name": name.strip() or "未命名分组", "items": []}
        self.folders.append(folder)
        self.save()
        return folder

    def rename_folder(self, folder_id: str, name: str) -> dict | None:
        folder = self.get_folder(folder_id)
        if folder is None:
            return None
        folder["name"] = name.strip() or folder["name"]
        self.save()
        return folder

    def delete_folder(self, folder_id: str) -> bool:
        folder = self.get_folder(folder_id)
        if folder is None:
            return False
        self.folders.remove(folder)
        self.save()
        return True

    def create_item(self, folder_id: str, title: str, text: str) -> dict | None:
        folder = self.get_folder(folder_id)
        if folder is None:
            return None
        item = {
            "id": uuid4().hex[:12],
            "title": title.strip() or "未命名话术",
            "text": text,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        folder.setdefault("items", []).append(item)
        self.save()
        return item

    def update_item(self, folder_id: str, item_id: str, title: str, text: str) -> dict | None:
        item = self.find_item(folder_id, item_id)
        if item is None:
            return None
        item["title"] = title.strip() or item["title"]
        item["text"] = text
        item["updated_at"] = time.time()
        self.save()
        return item

    def delete_item(self, folder_id: str, item_id: str) -> bool:
        folder = self.get_folder(folder_id)
        if folder is None:
            return False
        item = self.find_item(folder_id, item_id)
        if item is None:
            return False
        folder["items"].remove(item)
        self.save()
        return True
