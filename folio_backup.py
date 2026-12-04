"""Copy a consistent Folio workspace to a new file, including committed WAL data."""
import argparse
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def copy_workspace(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.exists():
        raise FileExistsError(f"Choose a new destination. {destination} already exists.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        snapshot = Path(staging) / "snapshot.sqlite"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
            with closing(sqlite3.connect(snapshot)) as writer:
                reader.backup(writer, pages=256)
                writer.execute("PRAGMA journal_mode=DELETE")
                required = {"work", "source", "span", "idx", "link", "message"}
                tables = {r[0] for r in writer.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not required <= tables:
                    raise ValueError("The source is missing Folio workspace tables.")
                if writer.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("SQLite integrity check failed.")
                if writer.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("The copy contains broken database references.")
        # Publish only after validation. Atomic hard-link creation avoids extra I/O and
        # protects an existing destination; fall back to exclusive copy when hard links
        # are denied or unsupported (e.g., Windows Access Denied or cross-volume EXDEV).
        try:
            os.link(snapshot, destination)
        except FileExistsError:
            raise
        except OSError:
            created = False
            try:
                with open(snapshot, "rb") as src, open(destination, "xb") as dst:
                    created = True
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                    dst.flush()
                    os.fsync(dst.fileno())
            except BaseException:
                if created:
                    try:
                        destination.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise
    return destination


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("destination", type=Path, help="new database filename")
    cli.add_argument("--source", type=Path, default=Path(os.getenv("ATLAS_DB", Path(__file__).with_name("data") / "workspace.sqlite")))
    args = cli.parse_args()
    try:
        print(copy_workspace(args.source, args.destination))
    except (OSError, sqlite3.Error, ValueError) as exc:
        cli.exit(1, f"Backup failed: {exc}\n")
