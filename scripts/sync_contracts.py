"""Copies the permission matrix from the parent repository's base branch (the single source).

  python scripts/sync_contracts.py           update contracts/permissions.json
  python scripts/sync_contracts.py --check   fail when the copy differs (CI)
"""

import sys
import urllib.request
from pathlib import Path

URL = (
    "https://raw.githubusercontent.com/Tunhoclaptrinh/smart-contract-services/"
    "base/packages/contracts/permissions.json"
)
TARGET = Path(__file__).resolve().parent.parent / "contracts" / "permissions.json"

remote = urllib.request.urlopen(URL, timeout=10).read()
if "--check" in sys.argv:
    if TARGET.read_bytes() != remote:
        print("contracts/permissions.json differs from the parent's base: run sync_contracts.py")
        sys.exit(1)
    print("permission matrix up to date")
else:
    TARGET.write_bytes(remote)
    print(f"updated {TARGET}")
