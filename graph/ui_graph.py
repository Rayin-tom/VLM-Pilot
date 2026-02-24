"""UI Graph - SQLite CRUD with FTS5 full-text search."""

import aiosqlite
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from graph.models import Screen, Element, Edge


# DDL statements for schema initialization
_DDL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS screens (
    screen_id       TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT DEFAULT '',
    elements_json   TEXT NOT NULL DEFAULT '[]',
    visible_data_json TEXT DEFAULT '[]',
    reference_screenshot TEXT DEFAULT '',
    confidence      REAL NOT NULL DEFAULT 0.8,
    discovered_at   TEXT NOT NULL,
    last_verified   TEXT NOT NULL,
    discovered_by   TEXT NOT NULL DEFAULT 'executor',
    scrollable      INTEGER NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS screens_fts USING fts5(
    screen_id,
    name,
    description,
    content=screens,
    content_rowid=rowid,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS edges (
    edge_id             TEXT PRIMARY KEY,
    from_screen         TEXT NOT NULL REFERENCES screens(screen_id),
    to_screen           TEXT NOT NULL REFERENCES screens(screen_id),
    action_description  TEXT NOT NULL DEFAULT '',
    trigger_element     TEXT NOT NULL DEFAULT '',
    coordinates_json    TEXT NOT NULL DEFAULT '{}',
    confidence          REAL NOT NULL DEFAULT 0.8,
    use_count           INTEGER NOT NULL DEFAULT 0,
    success_count       INTEGER NOT NULL DEFAULT 0,
    fail_count          INTEGER NOT NULL DEFAULT 0,
    last_used           TEXT DEFAULT NULL,
    discovered_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_screen);
CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_screen);

CREATE TABLE IF NOT EXISTS elements (
    element_id      TEXT PRIMARY KEY,
    screen_id       TEXT NOT NULL REFERENCES screens(screen_id),
    name            TEXT NOT NULL,
    type            TEXT NOT NULL DEFAULT 'button',
    x               INTEGER NOT NULL,
    y               INTEGER NOT NULL,
    width           INTEGER DEFAULT NULL,
    height          INTEGER DEFAULT NULL,
    description     TEXT DEFAULT '',
    confidence      REAL NOT NULL DEFAULT 0.8,
    explored        INTEGER NOT NULL DEFAULT 0,
    "order"         INTEGER DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_elements_screen ON elements(screen_id);

CREATE TABLE IF NOT EXISTS core_memory (
    block_name      TEXT PRIMARY KEY,
    content         TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);
"""

# FTS5 triggers for keeping content synced
_FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS screens_ai AFTER INSERT ON screens BEGIN
    INSERT INTO screens_fts(rowid, screen_id, name, description)
    VALUES (new.rowid, new.screen_id, new.name, new.description);
END;

CREATE TRIGGER IF NOT EXISTS screens_ad AFTER DELETE ON screens BEGIN
    INSERT INTO screens_fts(screens_fts, rowid, screen_id, name, description)
    VALUES ('delete', old.rowid, old.screen_id, old.name, old.description);
END;

CREATE TRIGGER IF NOT EXISTS screens_au AFTER UPDATE ON screens BEGIN
    INSERT INTO screens_fts(screens_fts, rowid, screen_id, name, description)
    VALUES ('delete', old.rowid, old.screen_id, old.name, old.description);
    INSERT INTO screens_fts(rowid, screen_id, name, description)
    VALUES (new.rowid, new.screen_id, new.name, new.description);
END;
"""


class UIGraph:
    """UI Graph backed by SQLite with FTS5 search."""

    def __init__(self, db_path: str = "data/db/ui_graph.db"):
        self.db_path = db_path
        self._db: Optional[aiosqlite.Connection] = None

    async def initialize(self) -> None:
        """Create database, tables, and FTS5 indexes."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_DDL)
        # FTS triggers - create separately (executescript handles multiple statements)
        await self._db.executescript(_FTS_TRIGGERS)
        # Schema migration: add columns that may not exist in older databases
        for migration in [
            "ALTER TABLE screens ADD COLUMN scrollable INTEGER NOT NULL DEFAULT 0",
            'ALTER TABLE elements ADD COLUMN "order" INTEGER DEFAULT NULL',
        ]:
            try:
                await self._db.execute(migration)
            except Exception:
                pass  # Column already exists
        await self._db.commit()
        print(f"[UIGraph] Initialized: {self.db_path}")

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None

    # ---- Screen CRUD ----

    async def add_screen(self, screen: Screen) -> str:
        """Insert or replace a screen node. Returns screen_id."""
        await self._db.execute(
            """INSERT OR REPLACE INTO screens
               (screen_id, name, description, elements_json, visible_data_json,
                reference_screenshot, confidence, discovered_at, last_verified,
                discovered_by, scrollable)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (screen.screen_id, screen.name, screen.description,
             screen.elements_json(), screen.visible_data_json(),
             screen.reference_screenshot, screen.confidence,
             screen.discovered_at, screen.last_verified, screen.discovered_by,
             int(screen.scrollable)),
        )
        # Also insert elements into elements table
        for elem in screen.elements:
            await self._db.execute(
                """INSERT OR REPLACE INTO elements
                   (element_id, screen_id, name, type, x, y, width, height,
                    description, confidence, explored, "order")
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (elem.element_id, elem.screen_id, elem.name, elem.type,
                 elem.x, elem.y, elem.width, elem.height,
                 elem.description, elem.confidence, int(elem.explored),
                 elem.order),
            )
        await self._db.commit()
        return screen.screen_id

    async def get_screen(self, screen_id: str) -> Optional[Screen]:
        """Get a screen by ID, including its elements."""
        async with self._db.execute(
            "SELECT * FROM screens WHERE screen_id = ?", (screen_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return self._row_to_screen(row)

    def _row_to_screen(self, row) -> Screen:
        """Convert a database row to a Screen object."""
        return Screen(
            screen_id=row["screen_id"],
            name=row["name"],
            description=row["description"],
            elements=Screen.elements_from_json(row["elements_json"]),
            visible_data=Screen.visible_data_from_json(row["visible_data_json"]),
            reference_screenshot=row["reference_screenshot"],
            confidence=row["confidence"],
            discovered_at=row["discovered_at"],
            last_verified=row["last_verified"],
            discovered_by=row["discovered_by"],
            scrollable=bool(row["scrollable"]) if "scrollable" in row.keys() else False,
        )

    async def add_elements(self, screen_id: str, elements: list[Element]) -> int:
        """Add or update elements for an existing screen. Returns count of elements added."""
        screen = await self.get_screen(screen_id)
        if not screen:
            return 0

        count = 0
        for elem in elements:
            await self._db.execute(
                """INSERT OR REPLACE INTO elements
                   (element_id, screen_id, name, type, x, y, width, height,
                    description, confidence, explored, "order")
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (elem.element_id, elem.screen_id, elem.name, elem.type,
                 elem.x, elem.y, elem.width, elem.height,
                 elem.description, elem.confidence, int(elem.explored),
                 elem.order),
            )
            count += 1

        # Update elements_json in screens table
        all_elems = await self._get_all_elements(screen_id)
        elems_json = json.dumps([e.to_dict() for e in all_elems], ensure_ascii=False)
        await self._db.execute(
            "UPDATE screens SET elements_json = ? WHERE screen_id = ?",
            (elems_json, screen_id),
        )
        await self._db.commit()
        return count

    async def _get_all_elements(self, screen_id: str) -> list[Element]:
        """Get all elements for a screen from the elements table."""
        elements = []
        async with self._db.execute(
            "SELECT * FROM elements WHERE screen_id = ? ORDER BY rowid",
            (screen_id,),
        ) as cursor:
            async for row in cursor:
                elements.append(Element(
                    element_id=row["element_id"],
                    screen_id=row["screen_id"],
                    name=row["name"],
                    type=row["type"],
                    x=row["x"],
                    y=row["y"],
                    width=row["width"],
                    height=row["height"],
                    description=row["description"],
                    confidence=row["confidence"],
                    explored=bool(row["explored"]),
                    order=row["order"] if "order" in row.keys() else None,
                ))
        return elements

    async def update_screen_metadata(self, screen_id: str, **kwargs) -> bool:
        """Update screen metadata fields. Returns True if screen exists."""
        screen = await self.get_screen(screen_id)
        if not screen:
            return False

        allowed = {"name", "description", "scrollable", "reference_screenshot"}
        sets = []
        values = []
        for key, val in kwargs.items():
            if key not in allowed:
                continue
            if key == "scrollable":
                sets.append("scrollable = ?")
                values.append(int(val))
            else:
                sets.append(f"{key} = ?")
                values.append(val)

        if not sets:
            return True

        sets.append("last_verified = ?")
        values.append(datetime.now().isoformat())
        values.append(screen_id)

        await self._db.execute(
            f"UPDATE screens SET {', '.join(sets)} WHERE screen_id = ?",
            tuple(values),
        )
        await self._db.commit()
        return True

    async def update_screen_verified(self, screen_id: str) -> None:
        """Update last_verified timestamp for a screen."""
        await self._db.execute(
            "UPDATE screens SET last_verified = ? WHERE screen_id = ?",
            (datetime.now().isoformat(), screen_id),
        )
        await self._db.commit()

    # ---- Edge CRUD ----

    async def add_edge(self, edge: Edge) -> str:
        """Insert or replace an edge. Returns edge_id."""
        await self._db.execute(
            """INSERT OR REPLACE INTO edges
               (edge_id, from_screen, to_screen, action_description, trigger_element,
                coordinates_json, confidence, use_count, success_count, fail_count,
                last_used, discovered_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (edge.edge_id, edge.from_screen, edge.to_screen,
             edge.action_description, edge.trigger_element,
             edge.coordinates_json(), edge.confidence,
             edge.use_count, edge.success_count, edge.fail_count,
             edge.last_used, edge.discovered_at),
        )
        await self._db.commit()
        return edge.edge_id

    async def get_edges_from(self, screen_id: str) -> list[Edge]:
        """Get all outgoing edges from a screen, ordered by confidence desc."""
        edges = []
        async with self._db.execute(
            "SELECT * FROM edges WHERE from_screen = ? ORDER BY confidence DESC",
            (screen_id,),
        ) as cursor:
            async for row in cursor:
                edges.append(Edge(
                    edge_id=row["edge_id"],
                    from_screen=row["from_screen"],
                    to_screen=row["to_screen"],
                    action_description=row["action_description"],
                    trigger_element=row["trigger_element"],
                    coordinates=Edge.coordinates_from_json(row["coordinates_json"]),
                    confidence=row["confidence"],
                    use_count=row["use_count"],
                    success_count=row["success_count"],
                    fail_count=row["fail_count"],
                    last_used=row["last_used"] or "",
                    discovered_at=row["discovered_at"],
                ))
        return edges

    async def get_edges_to(self, screen_id: str) -> list[Edge]:
        """Get all incoming edges to a screen."""
        edges = []
        async with self._db.execute(
            "SELECT * FROM edges WHERE to_screen = ? ORDER BY confidence DESC",
            (screen_id,),
        ) as cursor:
            async for row in cursor:
                edges.append(Edge(
                    edge_id=row["edge_id"],
                    from_screen=row["from_screen"],
                    to_screen=row["to_screen"],
                    action_description=row["action_description"],
                    trigger_element=row["trigger_element"],
                    coordinates=Edge.coordinates_from_json(row["coordinates_json"]),
                    confidence=row["confidence"],
                    use_count=row["use_count"],
                    success_count=row["success_count"],
                    fail_count=row["fail_count"],
                    last_used=row["last_used"] or "",
                    discovered_at=row["discovered_at"],
                ))
        return edges

    async def update_edge_stats(self, edge_id: str, success: bool) -> None:
        """Update edge usage stats and recalculate confidence."""
        now = datetime.now().isoformat()
        if success:
            await self._db.execute(
                """UPDATE edges SET
                   use_count = use_count + 1,
                   success_count = success_count + 1,
                   last_used = ?,
                   confidence = CAST(success_count + 1 AS REAL) / (use_count + 1) * 0.8 + 0.8 * 0.2
                   WHERE edge_id = ?""",
                (now, edge_id),
            )
        else:
            await self._db.execute(
                """UPDATE edges SET
                   use_count = use_count + 1,
                   fail_count = fail_count + 1,
                   last_used = ?,
                   confidence = CAST(success_count AS REAL) / (use_count + 1) * 0.8 + 0.8 * 0.2
                   WHERE edge_id = ?""",
                (now, edge_id),
            )
        await self._db.commit()

    # ---- Search ----

    async def search_screens(self, keywords: str, limit: int = 5) -> list[Screen]:
        """Search screens by keywords using FTS5."""
        if not keywords.strip():
            return []
        # FTS5 query: tokenize keywords for prefix matching
        fts_query = " OR ".join(f'"{w}"*' for w in keywords.strip().split() if w)
        screens = []
        try:
            async with self._db.execute(
                """SELECT s.* FROM screens s
                   JOIN screens_fts f ON s.screen_id = f.screen_id
                   WHERE screens_fts MATCH ?
                   ORDER BY rank
                   LIMIT ?""",
                (fts_query, limit),
            ) as cursor:
                async for row in cursor:
                    screens.append(self._row_to_screen(row))
        except Exception:
            # Fallback: LIKE query if FTS5 fails (e.g. special characters)
            async with self._db.execute(
                "SELECT * FROM screens WHERE name LIKE ? OR description LIKE ? LIMIT ?",
                (f"%{keywords}%", f"%{keywords}%", limit),
            ) as cursor:
                async for row in cursor:
                    screens.append(self._row_to_screen(row))
        return screens

    async def match_screen_by_elements(self, visible_names: list[str], min_overlap: int = 2) -> Optional[Screen]:
        """Match current screen by comparing visible element names against stored screens.

        Uses SQL aggregation on the elements table instead of full-table scan.
        Returns the screen with the most overlapping element names, or None if
        no screen meets the min_overlap threshold.
        """
        if not visible_names:
            return None

        placeholders = ",".join("?" * len(visible_names))
        sql = f"""
            SELECT screen_id, COUNT(*) as overlap
            FROM elements WHERE name IN ({placeholders})
            GROUP BY screen_id HAVING overlap >= ?
            ORDER BY overlap DESC LIMIT 1
        """
        async with self._db.execute(sql, (*visible_names, min_overlap)) as cursor:
            row = await cursor.fetchone()
            if row:
                return await self.get_screen(row["screen_id"])
        return None

    async def search_elements_by_name(self, name: str) -> list[tuple[str, Element]]:
        """Search elements by name across all screens. Returns (screen_id, Element) pairs."""
        results = []
        escaped = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        async with self._db.execute(
            "SELECT * FROM elements WHERE name LIKE ? ESCAPE '\\'", (f"%{escaped}%",)
        ) as cursor:
            async for row in cursor:
                elem = Element(
                    element_id=row["element_id"],
                    screen_id=row["screen_id"],
                    name=row["name"],
                    type=row["type"],
                    x=row["x"],
                    y=row["y"],
                    width=row["width"],
                    height=row["height"],
                    description=row["description"],
                    confidence=row["confidence"],
                    explored=bool(row["explored"]),
                    order=row["order"] if "order" in row.keys() else None,
                )
                results.append((row["screen_id"], elem))
        return results

    async def get_all_screen_ids(self) -> list[str]:
        """Get all screen IDs in the graph."""
        ids = []
        async with self._db.execute("SELECT screen_id FROM screens") as cursor:
            async for row in cursor:
                ids.append(row["screen_id"])
        return ids

    async def get_unexplored_elements(self, limit: int = 10) -> list[Element]:
        """Get elements that haven't been explored yet."""
        elements = []
        async with self._db.execute(
            "SELECT * FROM elements WHERE explored = 0 LIMIT ?", (limit,)
        ) as cursor:
            async for row in cursor:
                elements.append(Element(
                    element_id=row["element_id"],
                    screen_id=row["screen_id"],
                    name=row["name"],
                    type=row["type"],
                    x=row["x"],
                    y=row["y"],
                    width=row["width"],
                    height=row["height"],
                    description=row["description"],
                    confidence=row["confidence"],
                    explored=bool(row["explored"]),
                    order=row["order"] if "order" in row.keys() else None,
                ))
        return elements

    async def mark_element_explored(self, element_id: str) -> None:
        """Mark an element as explored."""
        await self._db.execute(
            "UPDATE elements SET explored = 1 WHERE element_id = ?",
            (element_id,),
        )
        await self._db.commit()
