"""Line-by-line JSONL checkpoint manager for crash-safe pause/resume."""

import json
from pathlib import Path
from typing import Any, Dict, List


class CheckpointManager:
    def __init__(self, checkpoint_path: Path):
        self.path = Path(checkpoint_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load_all(self) -> Dict[str, Dict[str, Any]]:
        records_by_url: Dict[str, Dict[str, Any]] = {}
        if not self.path.exists():
            return records_by_url
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    url = rec.get("Property_URL")
                    if url:
                        records_by_url[url] = rec
                except json.JSONDecodeError:
                    continue
        return records_by_url

    def append(self, record: Dict[str, Any]) -> None:
        clean_rec = {k: v for k, v in record.items() if not k.startswith("_")}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(clean_rec, ensure_ascii=False) + "\n")

    def save_all(self, records: List[Dict[str, Any]]) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            for rec in records:
                clean_rec = {k: v for k, v in rec.items() if not k.startswith("_")}
                f.write(json.dumps(clean_rec, ensure_ascii=False) + "\n")
