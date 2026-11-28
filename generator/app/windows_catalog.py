"""Public Windows setup keys for choosing an install image, not licenses.

Client edition data is vendored from Christoph Schneegans' WindowsEdition.json.
Server GVLKs are from Microsoft's KMS client key table; these are intended
for volume licensing media and require an appropriate activation method.
"""
from __future__ import annotations

import json
from pathlib import Path

_CLIENT_DATA = json.loads((Path(__file__).parent / "data" / "windows_client_editions.json").read_text(encoding="utf-8-sig"))
SERVER_GVLK = {
    "server2025_standard": ("Windows Server 2025 Standard", "TVRH6-WHNXV-R9WG3-9XRFY-MY832"),
    "server2025_datacenter": ("Windows Server 2025 Datacenter", "D764K-2NDRG-47T6Q-P8T8W-YP6DF"),
    "server2022_standard": ("Windows Server 2022 Standard", "VDYBN-27WPP-V4HQT-9VMD4-VMK7H"),
    "server2022_datacenter": ("Windows Server 2022 Datacenter", "WX4NM-KYWYW-QJJR4-XV3QB-6VM33"),
    "server2019_standard": ("Windows Server 2019 Standard", "N69G4-B89J2-4G8F4-WWYCC-J464C"),
    "server2019_datacenter": ("Windows Server 2019 Datacenter", "WMDGN-G9PQG-XVVXX-R3X43-63DFG"),
    "server2019_essentials": ("Windows Server 2019 Essentials", "WVDHN-86M7X-466P6-VHXV7-YY726"),
    "server2016_standard": ("Windows Server 2016 Standard", "WC2BQ-8NRM3-FDDYY-2BFGV-KHKQY"),
    "server2016_datacenter": ("Windows Server 2016 Datacenter", "CB7KF-BWN84-R7R2Y-793K2-8XDDG"),
    "server2016_essentials": ("Windows Server 2016 Essentials", "JCKRF-N37P4-C2D82-9YXRT-4M63B"),
}

CATALOG = {}
BY_SYSTEM = {"windows10": [], "windows11": [], "windows_server": []}
for system, label in (("windows10", "Windows 10"), ("windows11", "Windows 11")):
    for item in _CLIENT_DATA:
        if item.get("Visible"):
            edition_id = f"{system}_{item['Id']}"
            entry = {"id": edition_id, "label": f"{label} {item['DisplayName']}",
                     "key": item["ProductKey"], "system": system, "source": "Schneegans"}
            CATALOG[edition_id] = entry
            BY_SYSTEM[system].append(entry)
for edition_id, (label, key) in SERVER_GVLK.items():
    entry = {"id": edition_id, "label": label, "key": key,
             "system": "windows_server", "source": "Microsoft GVLK"}
    CATALOG[edition_id] = entry
    BY_SYSTEM["windows_server"].append(entry)


def edition_for(system: str, edition_id: str):
    entry = CATALOG.get(edition_id)
    return entry if entry and entry["system"] == system else None
