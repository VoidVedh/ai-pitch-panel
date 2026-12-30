"""Online-safe backup and restore for AI Pitch Panel SQLite DB and ChromaDB data."""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def create_backup(data_dir: Path, out_dir: Path) -> Path:
    data_dir = data_dir.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_file = data_dir / "pitch_panel.db"
    if not db_file.is_file():
        raise FileNotFoundError(f"SQLite database not found at {db_file}")

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_path = out_dir / f"pitch-panel-backup-{ts}.tar.gz"

    with tempfile.TemporaryDirectory(prefix="pitch_backup_") as td:
        stage = Path(td)
        # Online-safe SQLite snapshot (safe while WAL server is active!)
        dest_db = stage / "pitch_panel.db"
        src_conn = sqlite3.connect(str(db_file), timeout=30.0)
        dst_conn = sqlite3.connect(str(dest_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        for sub in ("chroma", "screenshots"):
            sub_path = data_dir / sub
            if sub_path.exists():
                shutil.copytree(sub_path, stage / sub)

        with tarfile.open(archive_path, "w:gz") as tar:
            for item in sorted(stage.iterdir()):
                tar.add(item, arcname=item.name)

    os.chmod(archive_path, 0o600)
    return archive_path


def restore_backup(archive_path: Path, data_dir: Path) -> None:
    archive_path = archive_path.resolve()
    data_dir = data_dir.resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(f"Backup archive not found: {archive_path}")
    data_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="pitch_restore_") as td:
        stage = Path(td)
        with tarfile.open(archive_path, "r:gz") as tar:
            # Safe extraction rejecting path traversal
            for member in tar.getmembers():
                target = (stage / member.name).resolve()
                if not str(target).startswith(str(stage.resolve())):
                    raise ValueError(f"Unsafe archive entry: {member.name}")
            tar.extractall(stage, filter="data")

        restored_db = stage / "pitch_panel.db"
        if not restored_db.is_file():
            raise ValueError("Archive does not contain pitch_panel.db")

        # Remove stale WAL/SHM files before replacing DB
        for suffix in ("", "-wal", "-shm"):
            p = data_dir / f"pitch_panel.db{suffix}"
            if p.exists():
                p.unlink()
        shutil.copy2(restored_db, data_dir / "pitch_panel.db")

        for sub in ("chroma", "screenshots"):
            src_sub = stage / sub
            dst_sub = data_dir / sub
            if src_sub.exists():
                if dst_sub.exists():
                    shutil.rmtree(dst_sub)
                shutil.copytree(src_sub, dst_sub)


def main() -> None:
    parser = argparse.ArgumentParser(description="Online-safe backup and restore for AI Pitch Panel.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create a timestamped backup archive")
    p_bak.add_argument("--data-dir", default="data", help="Path to data directory")
    p_bak.add_argument("--out-dir", default="backups", help="Directory to write backup archive")

    p_res = sub.add_parser("restore", help="Restore from a backup archive (stop server first)")
    p_res.add_argument("archive", help="Path to .tar.gz backup archive")
    p_res.add_argument("--data-dir", default="data", help="Target data directory")

    args = parser.parse_args()
    if args.cmd == "backup":
        arch = create_backup(Path(args.data_dir), Path(args.out_dir))
        print(f"Backup created (mode 0600): {arch}")
        print("Reminder: store ENCRYPTION_KEY / data/.secret_key separately in your secrets manager.")
    else:
        restore_backup(Path(args.archive), Path(args.data_dir))
        print(f"Restored backup into {args.data_dir}")


if __name__ == "__main__":
    main()
