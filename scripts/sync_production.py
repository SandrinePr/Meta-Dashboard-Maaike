"""Copy the production backup into a local database. Production is only read.

Usage from frontend: npm run sync:production
Requires MAAIKE_PERSIST_BACKUP_URL and MAAIKE_PERSIST_TOKEN in the project .env.
Tokens are not part of the backup and are not written here.
"""

from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from maaike.data_transfer import apply_import, validate_package
from maaike.db import initialize_database, transaction
from maaike.persist_remote import _get_github


def _reject_secrets(package: dict) -> None:
    banned = ("page_access_token", "user_access_token", "refresh_token", "access_token", "api_key")
    raw = str(package)
    for name in banned:
        if name in raw:
            raise SystemExit("De productiekopie bevat een geheim veld en is niet lokaal gezet.")


def main() -> None:
    load_dotenv(ROOT / ".env")
    fetched = _get_github(__import__("os").environ.get("MAAIKE_PERSIST_BACKUP_URL", ""))
    if not fetched.get("ok"):
        raise SystemExit(f"Productie lezen is niet gelukt ({fetched.get('reason')}). Er is lokaal niets vervangen.")
    package = fetched["data"]
    validate_package(package)
    _reject_secrets(package)
    target = ROOT / "data" / "local_from_production.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        backup_dir = ROOT / "data" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(target, backup_dir / f"local-before-production-sync-{stamp}.db")
    if target.exists():
        target.unlink()
    initialize_database(target)
    with transaction(target) as conn:
        apply_import(conn, package, overwrite=True)
    print(f"Lokale kopie staat in {target}.")
    print("Productie is niet gewijzigd. Deze kopie bevat geen Meta-tokens.")
    print("Start lokaal met:")
    print("  MAAIKE_DATABASE_PATH=data/local_from_production.db")
    print("  MAAIKE_DISABLE_SCHEDULERS=1")
    print("  DISABLE_COMPETITOR_SCHEDULER=1")
    print("Zet MAAIKE_PERSIST_ENABLED niet aan. Lokale acties schrijven niet terug naar productie.")


if __name__ == "__main__":
    main()
