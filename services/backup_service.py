"""
Product Catalog - Database Backup & Disaster Recovery Service
Provides scheduled and on-demand ACID snapshots using sqlite3.backup,
retention pruning, integrity verification, path traversal protection,
CLI disaster recovery commands, and cache invalidation after restore.
"""
import os
import sys
import sqlite3
import datetime
import logging
from config import Config
from services import cache_service, security_service

logger = logging.getLogger("product_catalog.backup")


def _get_backup_dir() -> str:
    backup_dir = Config.BACKUP_FOLDER
    try:
        os.makedirs(backup_dir, exist_ok=True)
    except OSError as exc:
        logger.warning(f"Backup directory unavailable ({backup_dir}): {exc}")
    return backup_dir


def _prune_old_backups(backup_dir: str, keep: int = None):
    """Keeps the newest N automated/scheduled backups so storage stays bounded."""
    limit = keep if keep is not None else getattr(Config, "MAX_BACKUP_RETENTION", 15)
    if limit <= 0 or not os.path.isdir(backup_dir):
        return
    try:
        files = [
            f for f in os.listdir(backup_dir)
            if f.endswith(".db") and f.startswith("catalog_backup_")
        ]
        # Never auto-prune pre_upgrade or pre_restore safety snapshots automatically unless > 2*limit
        regular = sorted(
            [f for f in files if "safety" not in f],
            key=lambda fn: os.path.getmtime(os.path.join(backup_dir, fn)),
            reverse=True,
        )
        for stale in regular[limit:]:
            ok, fpath = security_service.is_safe_contained_path(backup_dir, stale)
            if ok and os.path.isfile(fpath):
                os.remove(fpath)
                logger.info(f"Pruned expired backup snapshot: {stale}")
    except Exception as exc:
        logger.debug(f"Backup pruning skipped: {exc}")


def create_backup(label: str = "manual") -> dict:
    """Creates a consistent SQLite online backup snapshot using sqlite3.backup API."""
    backup_dir = _get_backup_dir()
    safe_label = "".join(c for c in label if c.isalnum() or c in ("_", "-"))[:24] or "manual"
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"catalog_backup_{safe_label}_{timestamp}.db"
    dest_path = os.path.join(backup_dir, filename)

    source_conn = None
    dest_conn = None
    try:
        source_conn = sqlite3.connect(Config.DATABASE, timeout=15)
        dest_conn = sqlite3.connect(dest_path)

        with dest_conn:
            source_conn.backup(dest_conn)

        dest_conn.close()
        dest_conn = None
        source_conn.close()
        source_conn = None

        file_size = os.path.getsize(dest_path)
        check_conn = sqlite3.connect(dest_path)
        try:
            integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()[0]
            product_count = check_conn.cursor().execute("SELECT count(*) FROM products").fetchone()[0]
        finally:
            check_conn.close()

        if integrity != "ok":
            raise RuntimeError(f"Snapshot integrity check failed: {integrity}")

        _prune_old_backups(backup_dir)
        logger.info(f"Database backup created: {filename} ({file_size} bytes, {product_count} products)")

        return {
            "success": True,
            "filename": filename,
            "size_bytes": file_size,
            "size_formatted": f"{file_size / 1024:.1f} KB" if file_size < 1024 * 1024 else f"{file_size / (1024 * 1024):.2f} MB",
            "product_count": product_count,
            "integrity": integrity,
            "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "message": f"Backup {filename} generated successfully",
        }
    except Exception as e:
        logger.error(f"Backup creation failed: {e}", exc_info=True)
        return {
            "success": False,
            "error": str(e),
            "message": f"Failed to create backup: {str(e)}",
        }
    finally:
        if dest_conn:
            dest_conn.close()
        if source_conn:
            source_conn.close()


def list_backups() -> list:
    """Returns metadata for existing snapshots inside BACKUP_DIR."""
    backup_dir = _get_backup_dir()
    if not os.path.isdir(backup_dir):
        return []
    backups = []

    candidates = [
        fname for fname in os.listdir(backup_dir) if fname.endswith(".db")
    ]
    candidates.sort(
        key=lambda fn: os.path.getmtime(os.path.join(backup_dir, fn)),
        reverse=True,
    )

    for fname in candidates:
        ok, fpath = security_service.is_safe_contained_path(backup_dir, fname)
        if not ok or not os.path.isfile(fpath):
            continue
        size = os.path.getsize(fpath)
        mod_time = datetime.datetime.fromtimestamp(os.path.getmtime(fpath)).strftime("%Y-%m-%d %H:%M:%S")

        prod_count = 0
        try:
            c = sqlite3.connect(fpath)
            try:
                prod_count = c.cursor().execute("SELECT count(*) FROM products").fetchone()[0]
            finally:
                c.close()
        except Exception:
            pass

        backups.append({
            "filename": fname,
            "size_bytes": size,
            "size_formatted": f"{size / 1024:.1f} KB" if size < 1024 * 1024 else f"{size / (1024 * 1024):.2f} MB",
            "created_at": mod_time,
            "product_count": prod_count,
        })

    return backups


def restore_backup(filename: str) -> dict:
    """Restores DB safely with path containment, pre-restore snapshot, and cache flush."""
    backup_dir = _get_backup_dir()
    ok, source_path = security_service.is_safe_contained_path(backup_dir, filename)
    clean_filename = os.path.basename(filename or "")

    if not ok or not clean_filename.endswith(".db") or not os.path.exists(source_path):
        return {"success": False, "message": f"Snapshot file {clean_filename} not found"}

    src_conn = None
    dest_conn = None
    try:
        test_conn = sqlite3.connect(source_path)
        try:
            integrity = test_conn.execute("PRAGMA integrity_check;").fetchone()[0]
        finally:
            test_conn.close()
        if integrity != "ok":
            return {"success": False, "message": "Backup integrity check failed; restore aborted"}

        pre_backup = create_backup(label="pre_restore_safety")

        src_conn = sqlite3.connect(source_path)
        dest_conn = sqlite3.connect(Config.DATABASE, timeout=15)
        with dest_conn:
            src_conn.backup(dest_conn)
        dest_conn.close()
        dest_conn = None
        src_conn.close()
        src_conn = None

        cache_service.cache_invalidate_prefix("catalog:")
        logger.info(f"Database successfully restored from snapshot {clean_filename}")
        return {
            "success": True,
            "restored_from": clean_filename,
            "safety_backup": pre_backup.get("filename"),
            "message": f"Database successfully restored from {clean_filename}",
        }
    except Exception as e:
        logger.error(f"Restore failed: {e}", exc_info=True)
        return {"success": False, "message": f"Restore failed: {str(e)}"}
    finally:
        if dest_conn:
            dest_conn.close()
        if src_conn:
            src_conn.close()


if __name__ == "__main__":
    # Server CLI recovery tool: python -m services.backup_service [backup|list|restore <filename>]
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "backup":
        label = sys.argv[2] if len(sys.argv) > 2 else "cli"
        print(create_backup(label=label))
    elif cmd == "list":
        for item in list_backups():
            print(f"{item['created_at']} | {item['size_formatted']:>9} | {item['product_count']:>3} SKUs | {item['filename']}")
    elif cmd == "restore" and len(sys.argv) > 2:
        print(restore_backup(sys.argv[2]))
    else:
        print("Usage: python -m services.backup_service [backup [label] | list | restore <filename>]")
