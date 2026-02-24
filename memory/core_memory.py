"""Core Memory - persistent key-value blocks for agent state."""

import aiosqlite
from typing import Optional


class CoreMemory:
    """Core memory: small set of named text blocks persisted in SQLite.

    Blocks: game_state, current_plan, user_prefs, agent_persona.
    Shares the same SQLite database as UIGraph (core_memory table).
    """

    BLOCKS = ["game_state", "current_plan", "user_prefs", "agent_persona"]

    def __init__(self, db: aiosqlite.Connection):
        self._db = db
        self._cache: dict[str, str] = {}

    async def initialize(self) -> None:
        """Load all blocks from SQLite into memory cache."""
        # Ensure default blocks exist
        from datetime import datetime
        now = datetime.now().isoformat()
        for block in self.BLOCKS:
            await self._db.execute(
                "INSERT OR IGNORE INTO core_memory (block_name, content, updated_at) VALUES (?, '', ?)",
                (block, now),
            )
        await self._db.commit()

        # Load into cache
        async with self._db.execute("SELECT block_name, content FROM core_memory") as cursor:
            async for row in cursor:
                self._cache[row[0]] = row[1]
        print(f"[CoreMemory] Loaded {len(self._cache)} blocks")

    async def get(self, block_name: str) -> str:
        """Get a memory block's content."""
        return self._cache.get(block_name, "")

    async def update(self, block_name: str, content: str) -> None:
        """Update a memory block and persist to SQLite."""
        from datetime import datetime
        self._cache[block_name] = content
        await self._db.execute(
            "INSERT OR REPLACE INTO core_memory (block_name, content, updated_at) VALUES (?, ?, ?)",
            (block_name, content, datetime.now().isoformat()),
        )
        await self._db.commit()
        print(f"[CoreMemory] Updated block '{block_name}': {content[:80]}...")

    def format_for_prompt(self) -> str:
        """Format all blocks for injection into VLM System Prompt."""
        parts = []
        for block in self.BLOCKS:
            content = self._cache.get(block, "")
            if content:
                parts.append(f"[{block}] {content}")
        if not parts:
            return ""
        return "## Agent Memory\n" + "\n".join(parts)
