"""Export the research log as one JSON-lines file per table:

    python -m app.export OUT_FOLDER"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.config import get_settings
from app.db import RESEARCH_TABLES, Database


def export(db: Database, folder: Path) -> dict[str, int]:
    folder.mkdir(parents=True, exist_ok=True)
    counts = {}
    for table in RESEARCH_TABLES:
        n = 0
        with (folder / f"{table}.jsonl").open("w", encoding="utf-8") as f:
            for row in db.iter_table(table):
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                n += 1
        counts[table] = n
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    db = Database(get_settings().database_path)
    try:
        for table, n in export(db, folder).items():
            print(f"{table}: {n} rows")
    finally:
        db.close()


if __name__ == "__main__":
    main()
