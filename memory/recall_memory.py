"""Recall Memory - recent action log stored as JSONL."""

import json
from datetime import datetime
from pathlib import Path
from typing import Optional


class RecallMemory:
    """Recall memory: append-only log of recent actions in JSONL format."""

    def __init__(self, log_path: str = "data/logs/recall.jsonl"):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    async def log_action(self, entry: dict) -> None:
        """Append an action entry to the log file."""
        entry.setdefault("timestamp", datetime.now().isoformat())
        line = json.dumps(entry, ensure_ascii=False)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    async def get_recent(self, n: int = 20) -> list[dict]:
        """Read the most recent N entries from the log."""
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").strip().split("\n")
        lines = [l for l in lines if l.strip()]
        recent = lines[-n:] if len(lines) > n else lines
        entries = []
        for line in recent:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries

    async def log_triple(
        self,
        screenshot_before: str,
        action: dict,
        screenshot_after: str,
        success: bool,
        task_id: str = "",
        step: int = 0,
        screen_id: str = "",
    ) -> None:
        """Log a complete action triple for pattern extraction (Phase 5).

        Args:
            screenshot_before: Path to screenshot taken before the action.
            action: Action dict with type, coordinates, text, etc.
            screenshot_after: Path to screenshot taken after the action.
            success: Whether the action succeeded.
            task_id: Optional task identifier.
            step: Step number within the task.
            screen_id: Optional screen_id from graph.
        """
        entry = {
            "type": "triple",
            "timestamp": datetime.now().isoformat(),
            "task_id": task_id,
            "step": step,
            "screen_id": screen_id,
            "screenshot_before": screenshot_before,
            "action": action,
            "screenshot_after": screenshot_after,
            "success": success,
        }
        await self.log_action(entry)

    async def get_triples(self, screen_id: str = None, n: int = 20) -> list[dict]:
        """Get recent triple records, optionally filtered by screen_id."""
        entries = await self.get_recent(n * 3)  # Fetch extra since not all are triples
        triples = [e for e in entries if e.get("type") == "triple"]
        if screen_id:
            triples = [t for t in triples if t.get("screen_id") == screen_id]
        return triples[-n:]

    async def get_recent_summary(self, n: int = 5) -> str:
        """Get a compact summary of recent actions for context."""
        entries = await self.get_recent(n)
        if not entries:
            return ""
        parts = []
        for e in entries:
            action = e.get("action", "?")
            target = e.get("target", "")
            result = e.get("result", "")
            parts.append(f"- {action} {target} -> {result}")
        return "## Recent Actions\n" + "\n".join(parts)
