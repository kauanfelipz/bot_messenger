"""Backup consistente do SQLite usando a API nativa de cópia."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from database.database import DB_PATH


def criar_backup(destino: str | Path, origem: str | Path | None = None) -> Path:
    """Cria um snapshot consistente sem interromper leitores do banco."""
    origem_path = Path(origem or DB_PATH)
    destino_path = Path(destino)
    destino_path.parent.mkdir(parents=True, exist_ok=True)
    if origem_path.resolve() == destino_path.resolve():
        raise ValueError("O destino do backup deve ser diferente do banco de origem.")
    if not origem_path.exists():
        raise FileNotFoundError(f"Banco não encontrado: {origem_path}")

    with sqlite3.connect(origem_path, timeout=10.0) as origem_db:
        with sqlite3.connect(destino_path) as destino_db:
            origem_db.backup(destino_db)
    return destino_path


if __name__ == "__main__":
    destino = Path("backups") / "produtos.sqlite"
    print(f"Backup criado em: {criar_backup(destino)}")
