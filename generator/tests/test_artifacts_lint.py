"""Static artifact compliance & PxeHub hardening tests."""
from __future__ import annotations

import asyncio
import base64
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

from app import main, platform, renderers, store, version


def _lint_batch_parentheses(script: str) -> list[str]:
    """Detect unescaped parentheses inside cmd.exe for/if (...) blocks."""
    errors: list[str] = []
    if "\r\n" not in script:
        errors.append("Batch script must use CRLF line endings")
    in_block = 0
    for idx, line in enumerate(script.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("rem "):
            continue
        if re.search(r"(?<!\|)\|(?!\|)", stripped) and "goto" in stripped.lower():
            errors.append(f"Line {idx}: pipe combined with goto breaks cmd.exe subshell: {stripped}")
        if in_block > 0 and stripped.startswith(")"):
            in_block -= 1
            continue
        if in_block > 0:
            # Strip quoted strings before checking raw parentheses in echo lines
            if stripped.lower().startswith("echo "):
                if "(" in stripped or ")" in stripped:
                    errors.append(f"Line {idx}: unescaped parenthesis in echo inside block: {stripped}")
        if stripped.endswith("("):
            in_block += 1
    if in_block != 0:
        errors.append(f"Unbalanced block depth at EOF: {in_block}")
    return errors


class ArtifactComplianceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        store.DATA = self.root
        store.DB = self.root / "generator.sqlite3"
        store.KEY = self.root / "secret.key"
        store.INITIAL = self.root / "initial-password.txt"
        platform.DATA = self.root / "platform"
        platform.IMAGES = platform.DATA / "images"
        platform.LINUX = platform.DATA / "linux"
        platform.WINPE = platform.DATA / "winpe"
        platform.DRIVERS = platform.DATA / "drivers"
        platform.POOLS = platform.DATA / "pools"
        platform.CONTROL = platform.DATA / "control"
        store.init()
        platform.init()

    def tearDown(self):
        self.tmp.cleanup()

    def test_version_and_healthz(self):
        self.assertEqual(version.APP_NAME, "PxeHub")
        self.assertEqual(version.APP_VERSION, "0.0.2")
        h = main.health()
        self.assertEqual(h["status"], "ok")
        self.assertEqual(h["app"], "PxeHub")
        self.assertEqual(h["version"], "0.0.2")

    def test_unattend_xml_compliance_matrix(self):
        combos = [
            ("windows10", "uefi", "manual", "PC-01", "", "dhcp", False),
            ("windows10", "uefi", "time", "PC-11280757299V", "PC-", "static", True),
            ("windows11", "uefi", "pure_random", renderers.pure_random_computer_name(), "", "static", True),
            ("windows_server", "bios", "random", renderers.random_computer_name("SRV-"), "SRV-", "static", True),
        ]
        for sys_name, fw, cmode, host, prefix, net_mode, dis_v6 in combos:
            plan = {
                "system": sys_name, "firmware": fw, "disk_mode": "wipe", "disk": "0",
                "hostname": host, "username": "zhou", "image_index": "1",
                "windows_password": "StrongPassword123!", "windows_auto_logon": True,
                "windows_product_key_preset": "none",
                "computer_name_mode": cmode, "computer_name_prefix": prefix,
                "windows_network_mode": net_mode,
                "windows_static_address": "10.10.10.88/24" if net_mode == "static" else "",
                "windows_gateway": "10.10.10.1" if net_mode == "static" else "",
                "windows_dns": "10.10.10.1,223.5.5.5" if net_mode == "static" else "",
                "windows_disable_ipv6": dis_v6,
                "windows_post_ps": "Write-Output 'hello'",
            }
            self.assertEqual(renderers.validate(plan), [], msg=f"validate failed for {combos}")
            for for_wim in (True, False):
                xml_bytes = renderers.render_windows(plan, for_wim=for_wim)
                root = ET.fromstring(xml_bytes)
                cname = root.findtext(".//{*}ComputerName")
                self.assertTrue(1 <= len(cname) <= 15)
                self.assertFalse(cname.isdigit())
                # All passwords must be Base64 encoded (PlainText=false)
                for pt in root.findall(".//{*}PlainText"):
                    self.assertEqual(pt.text, "false")
                admin_b64 = root.findtext(".//{*}AdministratorPassword/{*}Value")
                self.assertEqual(base64.b64decode(admin_b64).decode("utf-16le"), "StrongPassword123!AdministratorPassword")
                # Every FirstLogonCommands CommandLine must be <= 259 chars
                for cmd_el in root.findall(".//{*}FirstLogonCommands//{*}CommandLine"):
                    self.assertLessEqual(len(cmd_el.text), 259, msg=f"CommandLine too long ({len(cmd_el.text)}): {cmd_el.text}")
                # Every RunSynchronousCommand Path must be <= 259 chars
                for path_el in root.findall(".//{*}RunSynchronousCommand//{*}Path"):
                    self.assertLessEqual(len(path_el.text), 259)

    def test_first_logon_259_char_validation(self):
        plan = {
            "system": "windows10", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
            "hostname": "WIN10-A", "username": "admin", "image_index": "1",
            "windows_password": "StrongPassword123!", "windows_product_key_preset": "none",
            "windows_first_logon": "cmd /c " + ("A" * 260),
        }
        errs = renderers.validate(plan)
        self.assertTrue(any("259" in e for e in errs))

    def test_blob_encryption_backup_and_persistent_uefi_target(self):
        raw = b"<?xml version='1.0'?><unattend>secret</unattend>"
        sealed = store.seal_blob(raw)
        self.assertTrue(sealed.startswith(store.BLOB_MAGIC))
        self.assertNotIn(b"secret", sealed)
        self.assertEqual(store.open_blob(sealed), raw)
        # Legacy plaintext passthrough
        self.assertEqual(store.open_blob(raw), raw)
        # Backup DB
        bak = store.backup_db(keep=3)
        self.assertIsNotNone(bak)
        self.assertTrue(bak.is_file())
        # Persistent UEFI target
        platform._set_pending_uefi_target("AA:BB:CC:DD:EE:FF", "p4", ttl=60)
        self.assertEqual(platform._pop_pending_uefi_target("aa:bb:cc:dd:ee:ff"), "p4")
        self.assertIsNone(platform._pop_pending_uefi_target("aa:bb:cc:dd:ee:ff"))

    def test_deploy_cmd_batch_syntax_and_usb_guard(self):
        # Create minimal WIM + WinPE + profile + task and lint generated deploy.cmd
        wim_file = self.root / "test.wim"
        wim_file.write_bytes(b"MSWIM\x00\x00\x00" + b"0" * (11 * 1024 * 1024))
        async def _chunks(p: Path):
            yield p.read_bytes()
        wim_res = asyncio.run(platform._ingest_image("TestWin10.wim", _chunks(wim_file)))
        token, csrf = store.new_session()
        req = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        pe_dir = platform.WINPE / "abc"
        pe_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("boot.wim", "boot.sdi", "bcd-efi", "bcd-bios"):
            (pe_dir / fname).write_bytes(b"stub")
        with store.connect() as db:
            pe_id = db.execute(
                "INSERT INTO pxe_images(name,kind,path,sha256,size,boot_dir,created_at) VALUES (?,?,?,?,?,?,?)",
                ("WinPE.iso", "winpe", "winpe/abc", "abc" * 21 + "a", 12 * 1024 * 1024, "winpe/abc", 1),
            ).lastrowid
        prof = platform.create_profile(req, platform.ProfileInput(
            name="LintWin10", kind="windows", image_id=wim_res["id"],
            winpe_image_id=pe_id, firmware="uefi", wim_index=1, disk_number=0, windows_gb=0,
        ), csrf)
        mac = "aa:bb:cc:11:22:33"
        exp = 9999999999
        ticket = platform._signature(prof["id"], mac, exp)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            ipxe = platform.profile_script(None, prof["id"], mac, exp, ticket)
        m = re.search(r"/boot/win/(\d+)/(\d+)/([0-9a-f]+)/deploy\.cmd", ipxe)
        self.assertIsNotNone(m)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            deploy_cmd = platform.win_deploy_script(None, int(m[1]), int(m[2]), m[3]).body.decode("utf-8")
        self.assertEqual(_lint_batch_parentheses(deploy_cmd), [])
        self.assertIn(":usb_abort", deploy_cmd)
        self.assertIn("detail disk", deploy_cmd)

    def test_chunked_resumable_upload_and_deduplication(self):
        token, csrf = store.new_session()
        auth_headers = [(b"cookie", f"session={token}".encode())]
        payload_bytes = b"MSWIM\x00\x00\x00" + b"X" * (11 * 1024 * 1024)
        req_init = Request({"type": "http", "headers": auth_headers})
        init_res = platform.init_chunk_upload(
            req_init,
            platform.ChunkUploadInit(filename="ChunkedWin.wim", total_size=len(payload_bytes), last_modified=12345),
            csrf,
        )
        self.assertEqual(init_res["offset"], 0)
        mid = len(payload_bytes) // 2

        def _stream_req(data: bytes) -> Request:
            sent = False
            async def receive():
                nonlocal sent
                if sent:
                    return {"type": "http.request", "body": b"", "more_body": False}
                sent = True
                return {"type": "http.request", "body": data, "more_body": False}
            return Request({"type": "http", "headers": auth_headers}, receive)

        r1 = asyncio.run(platform.append_chunk_upload(
            _stream_req(payload_bytes[:mid]), init_res["upload_id"], "0", str(init_res["pool_id"]), csrf
        ))
        self.assertEqual(r1["offset"], mid)
        # Re-init must resume from mid!
        resume_res = platform.init_chunk_upload(
            req_init,
            platform.ChunkUploadInit(filename="ChunkedWin.wim", total_size=len(payload_bytes), last_modified=12345),
            csrf,
        )
        self.assertEqual(resume_res["offset"], mid)
        r2 = asyncio.run(platform.append_chunk_upload(
            _stream_req(payload_bytes[mid:]), init_res["upload_id"], str(mid), str(init_res["pool_id"]), csrf
        ))
        self.assertEqual(r2["offset"], len(payload_bytes))
        done1 = asyncio.run(platform.complete_chunk_upload(
            req_init, init_res["upload_id"], str(init_res["pool_id"]), csrf
        ))
        self.assertEqual(done1["kind"], "wim")
        self.assertFalse(done1["deduplicated"])
        # Re-uploading identical bytes must deduplicate cleanly
        init2 = platform.init_chunk_upload(
            req_init,
            platform.ChunkUploadInit(filename="ChunkedWinCopy.wim", total_size=len(payload_bytes), last_modified=99999),
            csrf,
        )
        asyncio.run(platform.append_chunk_upload(
            _stream_req(payload_bytes), init2["upload_id"], "0", str(init2["pool_id"]), csrf
        ))
        done2 = asyncio.run(platform.complete_chunk_upload(
            req_init, init2["upload_id"], str(init2["pool_id"]), csrf
        ))
        self.assertEqual(done2["id"], done1["id"])
        self.assertTrue(done2["deduplicated"])

    def test_pxe_menu_ordering_and_hiding(self):
        token, csrf = store.new_session()
        req = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        with store.connect() as db:
            i1 = db.execute(
                "INSERT INTO pxe_images(name,kind,path,sha256,size,kernel_path,initrd_path,created_at) VALUES (?,?,?,?,?,?,?,?)",
                ("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "images/u1.iso", "a" * 64, 15 * 1024**2, "linux/a/vmlinuz", "linux/a/initrd", 1),
            ).lastrowid
            i2 = db.execute(
                "INSERT INTO pxe_images(name,kind,path,sha256,size,boot_dir,created_at) VALUES (?,?,?,?,?,?,?)",
                ("WinServer2025.iso", "windows_iso", "winpe/b", "b" * 64, 15 * 1024**2, "winpe/b", 2),
            ).lastrowid
        # Default order: Ubuntu ISO then Windows ISO then MOK
        items = platform.get_pxe_menu_config(req)
        self.assertEqual([x["key"] for x in items], [f"i{i1}", f"i{i2}", "mok"])
        # Reorder Windows ISO first and hide Ubuntu ISO + MOK
        saved = platform.save_pxe_menu_config(
            req,
            platform.PxeMenuConfigInput(order=[f"i{i2}", f"i{i1}", "mok"], hidden=[f"i{i1}", "mok"]),
            csrf,
        )
        self.assertEqual([x["key"] for x in saved], [f"i{i2}", f"i{i1}", "mok"])
        self.assertTrue(saved[1]["hidden"])
        import time as _t
        platform.set_boot_password(req, platform.PxePassword(password="TestPxePass123"), csrf)
        mac = "aa:bb:cc:dd:ee:01"
        exp = int(_t.time()) + 300
        ticket = platform._boot_ticket(mac, exp)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            ipxe = platform.menu(None, mac, exp, ticket)
            grub = platform.grub_menu(None, mac).body.decode("utf-8")
        self.assertIn(f"item i{i2} WinServer2025.iso [Windows Original]", ipxe)
        self.assertNotIn(f"item i{i1}", ipxe)
        self.assertIn("WinServer2025.iso [Windows Original]", grub)
        self.assertNotIn("ubuntu-24.04-live-server-amd64.iso", grub)
        self.assertNotIn("Enroll PxeHub Secure Boot MOK Key", grub)
        # Reset restores all items
        reset = platform.reset_pxe_menu_config(req, csrf)
        self.assertFalse(any(x["hidden"] for x in reset))


if __name__ == "__main__":
    unittest.main()
