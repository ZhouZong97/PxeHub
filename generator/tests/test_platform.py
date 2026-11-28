import asyncio
import base64
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
import yaml
from starlette.requests import Request

from app import main, platform, store


class BootScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old = (store.DATA, store.DB, store.KEY, store.INITIAL,
                    platform.DATA, platform.IMAGES, platform.LINUX, platform.WINPE, platform.DRIVERS, platform.TFTP_WIN)
        store.DATA = self.root
        store.DB = self.root / "db.sqlite3"
        store.KEY = self.root / "secret.key"
        store.INITIAL = self.root / "initial-password.txt"
        platform.DATA = self.root / "platform"
        platform.IMAGES = platform.DATA / "images"
        platform.LINUX = platform.DATA / "linux"
        platform.WINPE = platform.DATA / "winpe"
        platform.DRIVERS = platform.DATA / "drivers"
        platform.TFTP_WIN = platform.DATA / "tftp-win"
        store.init()
        platform.init()
        with store.connect() as db:
            db.execute("INSERT INTO pxe_auth(id,password_hash) VALUES (1,?)", (store.ph.hash("test-boot-password"),))
            db.execute("""INSERT INTO pxe_images(id,name,kind,path,sha256,size,kernel_path,initrd_path,created_at)
                VALUES (1,'ubuntu-26.04.1-live-server-amd64.iso','ubuntu','images/test.iso','abc',123,
                'linux/test/vmlinuz','linux/test/initrd',1)""")
            db.execute("""INSERT INTO pxe_profiles(id,name,image_id,version_id,enabled,created_at,output,sha256,firmware)
                VALUES (1,'Test',1,1,1,1,?,?,'uefi')""", (b"#cloud-config\nautoinstall:\n  version: 1\n", "abc"))

    def tearDown(self):
        (store.DATA, store.DB, store.KEY, store.INITIAL,
         platform.DATA, platform.IMAGES, platform.LINUX, platform.WINPE, platform.DRIVERS, platform.TFTP_WIN) = self.old
        self.tmp.cleanup()

    def test_boot_script_downloads_iso_and_serves_snapshot(self):
        expiry = int(time.time()) + 600
        ticket = platform._boot_ticket("aa:bb:cc:dd:ee:ff", expiry)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090",
                                     "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            script = platform.profile_script(None, 1, "aa:bb:cc:dd:ee:ff", expiry, ticket)
            self.assertIn("url=http://10.0.0.5:8000/files/images/test.iso", script)
            # iPXE passes arguments verbatim: a GRUB-style "\;" would hide the seed from cloud-init.
            self.assertIn(" ds=nocloud-net;s=http://10.0.0.5:8090/boot/seed/", script)
            self.assertNotIn("\\", script)
            self.assertIn(" cloud-config-url=/dev/null", script)
            self.assertIn("iseq ${platform} efi", script)
            m = re.search(r"/boot/seed/1/aa:bb:cc:dd:ee:ff/(\d+)/([a-f0-9]{64})/", script)
            self.assertIsNotNone(m)
            expires, token = int(m[1]), m[2]
            served = platform.user_data(1, "aa:bb:cc:dd:ee:ff", expires, token).body
            self.assertIn(b"instance-id:", platform.meta_data(1, "aa:bb:cc:dd:ee:ff", expires, token).body)
            self.assertEqual(platform.vendor_data(1, "aa:bb:cc:dd:ee:ff", expires, token).body, b"#cloud-config\n{}\n")
            self.assertEqual(platform.network_config(1, "aa:bb:cc:dd:ee:ff", expires, token).body, b"")
            with self.assertRaises(HTTPException):
                platform.vendor_data(1, "aa:bb:cc:dd:ee:ff", expires, "0" * 64)
            with self.assertRaises(HTTPException):
                platform.network_config(1, "aa:bb:cc:dd:ee:ff", expires, "0" * 64)
        self.assertTrue(served.startswith(b"#cloud-config\n"))
        auto = yaml.safe_load(served)["autoinstall"]
        self.assertEqual(auto["version"], 1)
        self.assertIn("/installing", auto["early-commands"][-1])
        self.assertIn("/installed", auto["late-commands"][-1])
        self.assertIn("/failed", auto["error-commands"][-1])
        self.assertIn("/first_boot", auto["user-data"]["runcmd"][-1])
        self.assertIn("http://10.0.0.5:8090/boot/report/", auto["late-commands"][-1])
        with store.connect() as db:
            task = db.execute("SELECT status,client_mac FROM pxe_tasks ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(task["status"], "config_fetched")
        self.assertEqual(task["client_mac"], "aa:bb:cc:dd:ee:ff")

    def test_install_report_updates_task_without_regressing(self):
        expiry = int(time.time()) + 600
        ticket = platform._boot_ticket("aa:bb:cc:dd:ee:ff", expiry)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090",
                                     "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            script = platform.profile_script(None, 1, "aa:bb:cc:dd:ee:ff", expiry, ticket)
            m = re.search(r"/boot/seed/1/aa:bb:cc:dd:ee:ff/(\d+)/([a-f0-9]{64})/", script)
            served = platform.user_data(1, "aa:bb:cc:dd:ee:ff", int(m[1]), m[2]).body
        late = yaml.safe_load(served)["autoinstall"]["late-commands"][-1]
        task_id, expires, token = re.search(r"/boot/report/(\d+)/(\d+)/([a-f0-9]{64})/installed", late).groups()
        task_id, expires = int(task_id), int(expires)
        status = lambda: store.connect().execute("SELECT status FROM pxe_tasks WHERE id=?", (task_id,)).fetchone()[0]
        platform.install_report(task_id, expires, token, "installing")
        self.assertEqual(status(), "installing")
        platform.install_report(task_id, expires, token, "installed")
        self.assertEqual(status(), "installed")
        platform.install_report(task_id, expires, token, "installing")  # late/duplicate report must not regress
        self.assertEqual(status(), "installed")
        platform.install_report(task_id, expires, token, "first_boot")
        self.assertEqual(status(), "first_boot")
        with self.assertRaises(HTTPException):
            platform.install_report(task_id, expires, "0" * 64, "installed")
        with self.assertRaises(HTTPException):
            platform.install_report(task_id, expires, token, "rooted")
        stages = [r[0] for r in store.connect().execute("SELECT stage FROM pxe_boot_events ORDER BY id")]
        self.assertEqual(stages[-4:], ["installing", "installed", "installing", "first_boot"])

    def _make_iso(self, files: dict) -> Path:
        tree = self.root / f"tree-{len(list(self.root.iterdir()))}"
        for name, content in files.items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_bytes(content)
        (tree / "padding.bin").write_bytes(b"0" * (11 * 1024 * 1024))
        iso = tree.with_suffix(".iso")
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-R", "-o", str(iso), str(tree)],
                       check=True, capture_output=True)
        return iso

    @staticmethod
    def _chunks(iso: Path):
        async def chunks():
            with iso.open("rb") as file:
                while chunk := file.read(128 * 1024):
                    yield chunk
        return chunks()

    def test_winpe_iso_upload_menu_and_wimboot_script(self):
        iso = self._make_iso({"Sources/BOOT.WIM": b"wim", "Boot/boot.sdi": b"sdi", "Boot/BCD": b"bios-bcd",
                              "EFI/Microsoft/Boot/BCD": b"efi-bcd"})
        result = asyncio.run(platform._ingest_image("WinPE_amd64.iso", self._chunks(iso)))
        self.assertEqual(result["kind"], "winpe")
        folder = platform.WINPE / result["sha256"]
        self.assertEqual((folder / "boot.wim").read_bytes(), b"wim")
        self.assertEqual((folder / "bcd-bios").read_bytes(), b"bios-bcd")
        self.assertEqual((folder / "bcd-efi").read_bytes(), b"efi-bcd")
        mac = "aa:bb:cc:dd:ee:ff"
        expiry = int(time.time()) + 600
        ticket = platform._boot_ticket(mac, expiry)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090",
                                     "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            menu = platform.menu(None, mac, expiry, ticket)
            script = platform.image_script(None, result["id"], mac, expiry, ticket)
        self.assertIn(f"item i{result['id']} WinPE_amd64.iso [WinPE]", menu)
        self.assertIn("kernel http://10.0.0.5:8000/bootfiles/wimboot", script)
        self.assertIn(f"initrd --name BCD http://10.0.0.5:8000/files/winpe/{result['sha256']}/bcd-efi BCD", script)
        self.assertIn(f"initrd --name BCD http://10.0.0.5:8000/files/winpe/{result['sha256']}/bcd-bios BCD", script)
        self.assertIn("initrd --name boot.wim", script)
        self.assertIn("/boot.wim boot.wim", script)
        token, csrf = store.new_session()
        request = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        platform.delete_image(request, result["id"], csrf)
        self.assertFalse(folder.exists())
        self.assertFalse((platform.IMAGES / f"{result['sha256']}.iso").exists())

    def test_unknown_iso_is_rejected_and_not_kept(self):
        iso = self._make_iso({"readme.txt": b"nothing bootable"})
        with self.assertRaises(HTTPException) as rejected:
            asyncio.run(platform._ingest_image("random-tools.iso", self._chunks(iso)))
        self.assertEqual(rejected.exception.status_code, 422)
        self.assertFalse(list(platform.IMAGES.iterdir()))
        self.assertFalse(list(platform.WINPE.iterdir()))
        with store.connect() as db:
            row = db.execute("SELECT action, detail FROM audit WHERE action='pxe_import_image_failed' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("random-tools.iso", row["detail"])

    def test_windows_iso_and_custom_wim_deploy_uefi_and_bios(self):
        # 1. Upload original Windows ISO (contains both boot.wim and install.wim)
        win_iso = self._make_iso({
            "Sources/BOOT.WIM": b"bootwim", "Sources/INSTALL.WIM": b"MSWIM\x00\x00\x00install",
            "Boot/boot.sdi": b"sdi", "Boot/BCD": b"bios-bcd", "EFI/Microsoft/Boot/BCD": b"efi-bcd",
        })
        iso_res = asyncio.run(platform._ingest_image("Win11_24H2_x64.iso", self._chunks(win_iso)))
        self.assertEqual(iso_res["kind"], "windows_iso")
        self.assertTrue((platform.WINPE / iso_res["sha256"] / "install.wim").is_file())
        self.assertFalse((platform.IMAGES / f"{iso_res['sha256']}.iso").exists())

        # 2. Upload standalone Easy Sysprep custom .wim
        es_wim = self.root / "ES_Win10.wim"
        es_wim.write_bytes(b"MSWIM\x00\x00\x00" + b"0" * (11 * 1024 * 1024))
        wim_res = asyncio.run(platform._ingest_image("ES_Win10.wim", self._chunks(es_wim)))
        self.assertEqual(wim_res["kind"], "wim")

        # Invalid WIM header must be rejected
        bad_wim = self.root / "fake.wim"
        bad_wim.write_bytes(b"NOTAWIM!" + b"0" * (11 * 1024 * 1024))
        with self.assertRaises(HTTPException):
            asyncio.run(platform._ingest_image("fake.wim", self._chunks(bad_wim)))

        # 3. Create pure WIM (Easy Sysprep) BIOS profile with C: 100GB + D: staging
        token, csrf = store.new_session()
        req = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        es_prof = platform.create_profile(req, platform.ProfileInput(
            name="ES-Win10-BIOS", kind="windows", image_id=wim_res["id"],
            winpe_image_id=iso_res["id"], firmware="bios", wim_index=1, disk_number=0, windows_gb=100,
        ), csrf)

        # 4. Save a Windows unattended plan (random hostname + domain join + PS1) and create UEFI Windows Auto profile
        win_plan_payload = {
            **main.blank(), "system": "windows11", "name": "Win11 Auto", "firmware": "uefi",
            "disk_mode": "wipe", "disk": "0", "computer_name_mode": "random", "computer_name_prefix": "LAB-",
            "username": "admin", "install_password": "StrongPassword123!", "windows_auto_logon": "on",
            "windows_product_key_preset": "none", "image_index": "2",
            "join_domain": "on", "domain_name": "corp.local", "domain_user": "joiner", "domain_password": "JoinPass123!",
            "windows_post_ps": "Write-Output 'Done'",
        }
        body = json.dumps(win_plan_payload).encode()
        sent = False
        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        save_req = Request({"type": "http", "method": "POST",
                            "headers": [(b"cookie", f"session={token}".encode()),
                                        (b"x-csrf-token", csrf.encode()),
                                        (b"content-type", b"application/json")]}, receive)
        saved = asyncio.run(main.api_save_plan(save_req))
        auto_prof = platform.create_profile(req, platform.ProfileInput(
            name="Win11-Auto-UEFI", kind="windows", image_id=iso_res["id"],
            version_id=saved["version_id"], wim_index=2, disk_number=0, windows_gb=0,
        ), csrf)

        # 5. Verify menu, wimboot scripts, deploy.cmd (BIOS ES vs UEFI Auto), dynamic random Unattend.xml, PS1
        mac = "aa:bb:cc:dd:ee:ff"
        exp = int(time.time()) + 600
        ticket = platform._boot_ticket(mac, exp)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            menu = platform.menu(None, mac, exp, ticket)
            self.assertIn(f"item p{es_prof['id']} ES-Win10-BIOS [Windows WIM]", menu)
            self.assertIn(f"item p{auto_prof['id']} Win11-Auto-UEFI [Windows Auto]", menu)

            # Pure WIM (ES) BIOS deploy.cmd: MBR + D:\_ppp staging + NO Unattend.xml overwrite
            es_ipxe = platform.profile_script(None, es_prof["id"], mac, exp, ticket)
            self.assertIn("iseq ${platform} pcbios", es_ipxe)
            self.assertIn("initrd --name winpeshl.ini", es_ipxe)
            m_es = re.search(r"/boot/win/(\d+)/(\d+)/([a-f0-9]{64})/deploy\.cmd", es_ipxe)
            self.assertIsNotNone(m_es)
            es_cmd = platform.win_deploy_script(None, int(m_es[1]), int(m_es[2]), m_es[3]).body.decode()
            self.assertIn("convert mbr", es_cmd)
            self.assertIn("assign letter=D", es_cmd)
            self.assertIn("D:\\_ppp\\install.wim", es_cmd)
            self.assertIn("bcdboot W:\\Windows /s S: /f BIOS", es_cmd)
            self.assertNotIn("Unattend.xml", es_cmd)

            # Windows Auto UEFI deploy.cmd: GPT + Unattend.xml + post-install.ps1 + dynamic unique random hostname
            auto_ipxe_1 = platform.profile_script(None, auto_prof["id"], mac, exp, ticket)
            auto_ipxe_2 = platform.profile_script(None, auto_prof["id"], mac, exp, ticket)
            self.assertIn("iseq ${platform} efi", auto_ipxe_1)
            m1 = re.search(r"/boot/win/(\d+)/(\d+)/([a-f0-9]{64})/deploy\.cmd", auto_ipxe_1)
            m2 = re.search(r"/boot/win/(\d+)/(\d+)/([a-f0-9]{64})/deploy\.cmd", auto_ipxe_2)
            cmd1 = platform.win_deploy_script(None, int(m1[1]), int(m1[2]), m1[3]).body.decode()
            self.assertIn("convert gpt", cmd1)
            self.assertIn("/Index:2", cmd1)
            self.assertIn("bcdboot W:\\Windows /s S: /f UEFI", cmd1)
            self.assertIn("W:\\Windows\\Panther\\Unattend.xml", cmd1)
            self.assertIn("W:\\Windows\\Setup\\Scripts\\post-install.ps1", cmd1)

            xml1 = platform.win_deploy_unattend(None, int(m1[1]), int(m1[2]), m1[3]).body.decode()
            xml2 = platform.win_deploy_unattend(None, int(m2[1]), int(m2[2]), m2[3]).body.decode()
            name1 = re.search(r"<ComputerName>([^<]+)</ComputerName>", xml1)[1]
            name2 = re.search(r"<ComputerName>([^<]+)</ComputerName>", xml2)[1]
            self.assertTrue(name1.startswith("LAB-") and name2.startswith("LAB-"))
            self.assertNotEqual(name1, name2)
            self.assertIn("<JoinDomain>corp.local</JoinDomain>", xml1)
            self.assertNotIn('pass="windowsPE"', xml1)
            ps1 = platform.win_deploy_post_ps(int(m1[1]), int(m1[2]), m1[3]).body
            self.assertTrue(ps1.startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"Write-Output 'Done'", ps1)
            self.assertIn(b"Unattend.xml", ps1)
            # Verify computer_name saved on task
            with store.connect() as db:
                saved_name = db.execute("SELECT computer_name FROM pxe_tasks WHERE id=?", (int(m1[1]),)).fetchone()[0]
            self.assertEqual(saved_name, name1)

    def test_menu_uses_ascii_iso_name(self):
        expiry = int(time.time()) + 600
        ticket = platform._boot_ticket("aa:bb:cc:dd:ee:ff", expiry)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090"}):
            menu = platform.menu(None, "aa:bb:cc:dd:ee:ff", expiry, ticket)
        self.assertIn("menu PxeHub Boot Menu", menu)
        self.assertIn("ubuntu-26.04.1-live-server-amd64.iso", menu)
        self.assertIn("item i1 ubuntu-26.04.1-live-server-amd64.iso [Original ISO]", menu)
        self.assertLess(menu.index("item i1"), menu.index("item p1"))
        self.assertTrue(menu.isascii())

    def test_boot_menu_password_and_local_options(self):
        mac = "aa:bb:cc:dd:ee:ff"
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090"}):
            start = platform.start_menu(None, mac)
            self.assertIn("Boot local hard disk", start)
            self.assertIn("Boot local CD/DVD", start)
            self.assertIn("login ||", start)
            with self.assertRaises(HTTPException):
                platform.menu(None, mac)
            request = Request({"type": "http", "client": ("10.0.0.8", 1000), "headers": []})
            wrong = base64.b64encode(b"admin:wrong").decode()
            self.assertIn("Invalid PXE password", platform.boot_auth(request, mac, "Basic " + wrong))
            correct = base64.b64encode(b"admin:test-boot-password").decode()
            script = platform.boot_auth(request, mac, "Basic " + correct)
            self.assertIn("/boot/menu.ipxe?mac=", script)
            self.assertNotIn("test-boot-password", script)
            expiry = int(time.time()) + 600
            ticket = platform._boot_ticket(mac, expiry)
            with self.assertRaises(HTTPException):
                platform.image_script(None, 1, mac, expiry, "bad-ticket")
            self.assertIn("[Original ISO]", platform.menu(None, mac, expiry, ticket))

    def test_image_can_be_deleted_after_optional_binding_is_removed(self):
        token, csrf = store.new_session()
        request = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        (platform.IMAGES / "abc.iso").write_bytes(b"iso")
        extracted = platform.LINUX / "abc"
        extracted.mkdir()
        (extracted / "vmlinuz").write_bytes(b"kernel")
        with self.assertRaises(HTTPException) as blocked:
            platform.delete_image(request, 1, csrf)
        self.assertEqual(blocked.exception.status_code, 409)
        platform.delete_profile(request, 1, csrf)
        self.assertEqual(platform.delete_image(request, 1, csrf)["deleted"], True)
        self.assertFalse((platform.IMAGES / "abc.iso").exists())
        self.assertFalse(extracted.exists())
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pxe_images").fetchone()[0], 0)

    def test_arco_plan_api_saves_and_masks_secret(self):
        token, csrf = store.new_session()
        payload = {**main.blank(), "name": "Ubuntu 测试", "disk": "/dev/sda",
                   "hostname": "lab-01", "username": "admin", "install_password": "example-password",
                   "ubuntu_timezone": "Asia/Shanghai", "ubuntu_efi_mb": "512",
                   "ubuntu_ssh_install": "on", "ubuntu_source_enabled": "on"}
        body = json.dumps(payload).encode()
        sent = False
        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        request = Request({"type": "http", "method": "POST",
                           "headers": [(b"cookie", f"session={token}".encode()),
                                       (b"x-csrf-token", csrf.encode()),
                                       (b"content-type", b"application/json")]}, receive)
        result = asyncio.run(main.api_save_plan(request))
        read_request = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        editor = main.api_plan_editor(read_request, result["id"])
        self.assertEqual(editor["plan"]["password_hash"], "")
        self.assertEqual(editor["versions"][0]["id"], result["version_id"])
        shown = main.api_preview(read_request, result["id"], result["version_id"])
        self.assertNotIn("$6$", shown["content"])
        self.assertIn("********", shown["content"])

    def test_uploaded_iso_has_manual_boot_script(self):
        expiry = int(time.time()) + 600
        ticket = platform._boot_ticket("aa:bb:cc:dd:ee:ff", expiry)
        with patch.dict(os.environ, {"PXE_FILES_URL": "http://10.0.0.5:8000"}):
            script = platform.image_script(None, 1, "aa:bb:cc:dd:ee:ff", expiry, ticket)
        self.assertIn("kernel http://10.0.0.5:8000/files/linux/test/vmlinuz", script)
        self.assertIn("url=http://10.0.0.5:8000/files/images/test.iso", script)
        self.assertNotIn("autoinstall", script)

    def test_streamed_iso_upload_extracts_boot_files(self):
        source = self.root / "source" / "casper"
        source.mkdir(parents=True)
        (source / "vmlinuz").write_bytes(b"test kernel")
        (source / "initrd").write_bytes(b"test initrd")
        (source.parent / "padding.bin").write_bytes(b"0" * (11 * 1024 * 1024))
        iso = self.root / "ubuntu.iso"
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-o", str(iso), str(source.parent)],
                       check=True, capture_output=True)
        async def chunks():
            with iso.open("rb") as file:
                while chunk := file.read(128 * 1024):
                    yield chunk
        result = asyncio.run(platform._ingest_image("ubuntu-24.04.4-live-server-amd64.iso", chunks()))
        self.assertTrue((platform.IMAGES / f"{result['sha256']}.iso").exists())
        self.assertEqual((platform.LINUX / result["sha256"] / "vmlinuz").read_bytes(), b"test kernel")
        self.assertEqual((platform.LINUX / result["sha256"] / "initrd").read_bytes(), b"test initrd")
        self.assertFalse(list(platform.IMAGES.glob("*.upload")))

    def test_background_reads_do_not_extend_idle_session(self):
        token, _ = store.new_session()
        with store.connect() as db:
            before = db.execute("SELECT last_active FROM sessions").fetchone()[0]
        with patch("app.store.time.time", return_value=before + 30):
            self.assertIsNotNone(store.session(token))
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT last_active FROM sessions").fetchone()[0], before)
            self.assertIsNotNone(store.session(token, touch=True))
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT last_active FROM sessions").fetchone()[0], before + 30)

    def test_expired_or_modified_ticket_is_rejected(self):
        expiry = int(time.time()) + 60
        token = platform._signature(1, "aa:bb:cc:dd:ee:ff", expiry)
        with self.assertRaises(HTTPException):
            platform._check_ticket(1, "aa:bb:cc:dd:ee:00", expiry, token)
        with self.assertRaises(HTTPException):
            platform._check_ticket(1, "aa:bb:cc:dd:ee:ff", int(time.time()) - 1, token)

    def test_driver_pack_auto_classify_multi_pack_merge_model_match_and_delete(self):
        import io, zipfile
        def make_zip(entries: dict) -> Path:
            p = self.root / f"drv-{len(list(self.root.iterdir()))}.zip"
            with zipfile.ZipFile(p, "w") as zf:
                for k, v in entries.items():
                    zf.writestr(k, v)
            return p

        # Pack 1: VirtIO (storage + net + display + balloon + .pdb ignored + macOS __MACOSX ignored)
        z1 = make_zip({
            "2k22/vioscsi.inf": "[Version]\nClass=SCSIAdapter\n".encode("utf-16-le"),
            "2k22/vioscsi.sys": b"sys1",
            "2k22/vioscsi.pdb": b"debug-symbols-ignored",
            "2k22/netkvm.inf": b"[Version]\nClass=Net\n",
            "2k22/netkvm.sys": b"sys2",
            "2k22/viogpudo.inf": b"[Version]\nClass=Display\n",
            "2k22/balloon.inf": b"[Version]\nClass=System\n",
            "__MACOSX/2k22/._vioscsi.inf": b"junk",
        })
        # Pack 2: Another NIC pack with SAME filename netkvm.inf
        z2 = make_zip({
            "2k22/netkvm.inf": b"[Version]\nClassGUID={4d36e972-e325-11ce-bfc1-08002be10318}\n",
            "2k22/netkvm.sys": b"sys-pack2",
        })
        # Pack 3: Dell-only pack (must NOT match QEMU)
        z3 = make_zip({
            "dell/iaStor.inf": b"[Version]\nClass=SCSIAdapter\n",
            "dell/iaStor.sys": b"dell-sys",
        })
        d1 = asyncio.run(platform._ingest_driver("virtio-2k22.zip", self._chunks(z1), model_match="QEMU"))
        d2 = asyncio.run(platform._ingest_driver("extra-net.zip", self._chunks(z2), model_match=""))
        d3 = asyncio.run(platform._ingest_driver("dell-raid.zip", self._chunks(z3), model_match="Dell,OptiPlex"))
        self.assertEqual((d1["storage"], d1["network"], d1["graphics"], d1["other"]), (1, 1, 1, 1))
        self.assertTrue(d1["has_winpe"])
        self.assertEqual(d2["network"], 1)

        win_iso = self._make_iso({
            "Sources/BOOT.WIM": b"bootwim", "Sources/INSTALL.WIM": b"MSWIM\x00\x00\x00install",
            "Boot/boot.sdi": b"sdi", "Boot/BCD": b"bios-bcd", "EFI/Microsoft/Boot/BCD": b"efi-bcd",
        })
        iso_res = asyncio.run(platform._ingest_image("Win2022.iso", self._chunks(win_iso)))
        token, csrf = store.new_session()
        req = Request({"type": "http", "headers": [(b"cookie", f"session={token}".encode())]})
        prof = platform.create_profile(req, platform.ProfileInput(
            name="Win2022-PVE", kind="windows", image_id=iso_res["id"], firmware="uefi",
        ), csrf)
        mac = "aa:bb:cc:dd:ee:ff"
        exp = int(time.time()) + 600
        ticket = platform._boot_ticket(mac, exp)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            ipxe = platform.profile_script(None, prof["id"], mac, exp, ticket, mfr="QEMU", prod="Standard PC (Q35)")
            self.assertIn("initrd --name pppfetch.exe", ipxe)
            self.assertIn("initrd --name winpe-drv.pak", ipxe)
            self.assertNotIn("winpe-drv.wim", ipxe)
            # Direct [Windows Original] boot injects matched WinPE drivers and mounts SMB setup.exe
            pe_ipxe = platform.image_script(None, iso_res["id"], mac, exp, ticket, mfr="QEMU", prod="Standard PC (Q35)")
            self.assertIn("initrd --name winpe-drv.pak", pe_ipxe)
            self.assertIn(f"/boot/win/orig-setup/{iso_res['id']}.cmd", pe_ipxe)
            self.assertIn("initrd --name drv.xml", pe_ipxe)
            orig_cmd = platform.winpe_original_setup_cmd(iso_res["id"], mac, exp, ticket).body.decode()
            self.assertIn("net use Z: \\\\10.0.0.5\\winpe", orig_cmd)
            self.assertIn(f"Z:\\{iso_res['sha256']}\\iso\\sources\\setup.exe", orig_cmd)
            self.assertIn("/unattend:X:\\Windows\\System32\\drv.xml", orig_cmd)
            self.assertNotIn("/InstallDrivers:", orig_cmd)
            self.assertIn("Microsoft-Windows-PnpCustomizationsWinPE", platform.winpe_driver_unattend_xml().body.decode())
            # Test disabling PXE boot password allows direct menu without ticket, and 10-char password works
            platform.set_boot_password(req, platform.PxePassword(password="0123456789"), csrf)
            platform.set_boot_password_enabled(req, platform.PxeSwitch(enabled=False), csrf)
            start_no_pw = platform.start_menu(None, mac)
            self.assertNotIn("login ||", start_no_pw)
            self.assertIn("/boot/menu.ipxe?mac=", start_no_pw)
            self.assertIn("menu PxeHub Boot Menu", platform.menu(None, mac))
            platform.set_boot_password_enabled(req, platform.PxeSwitch(enabled=True), csrf)
            self.assertIn("login ||", platform.start_menu(None, mac))
            m = re.search(r"/boot/win/(\d+)/(\d+)/([a-f0-9]{64})/deploy\.cmd", ipxe)
            task_id, win_exp, win_tok = int(m[1]), int(m[2]), m[3]
            merged = platform.win_deploy_winpe_drivers(task_id, win_exp, win_tok).body
            self.assertTrue(merged.startswith(b"MSWIM\x00\x00\x00"))
            merged_path = self.root / "merged.wim"
            merged_path.write_bytes(merged)
            listing = subprocess.run(["wimlib-imagex", "dir", str(merged_path), "1"],
                                     check=True, capture_output=True, text=True).stdout
            self.assertIn(f"/pack-{d1['id']}/2k22/vioscsi.inf", listing)
            self.assertIn(f"/pack-{d1['id']}/2k22/netkvm.inf", listing)
            self.assertIn(f"/pack-{d2['id']}/2k22/netkvm.inf", listing)
            self.assertNotIn("viogpudo.inf", listing)
            self.assertNotIn("vioscsi.pdb", listing)
            self.assertNotIn(f"/pack-{d3['id']}/", listing)
            cmd = platform.win_deploy_script(None, task_id, win_exp, win_tok).body.decode()
            self.assertIn("copy /y X:\\Windows\\System32\\winpe-drv.pak X:\\winpe-drv.wim", cmd)
            self.assertIn("dism /Apply-Image /ImageFile:X:\\winpe-drv.wim", cmd)
            self.assertIn("pppfetch.exe", cmd)
            self.assertNotIn("tar.exe", cmd)
            self.assertNotIn("curl.exe", cmd)
            self.assertIn("drvload", cmd)
            self.assertIn("wpeutil InitializeNetwork", cmd)
            self.assertIn(f"pack-{d1['id']}", cmd)
            self.assertIn(f"pack-{d2['id']}", cmd)
            self.assertNotIn(f"pack-{d3['id']}", cmd)

        platform.update_driver(req, d1["id"], platform.DriverUpdate(enabled=False), csrf)
        self.assertEqual(len(platform._match_drivers("all", "QEMU", "winpe")), 1)
        platform.delete_driver(req, d1["id"], csrf)
        self.assertFalse((platform.DRIVERS / d1["sha256"]).exists())

    def test_uefi_secure_boot_grub_menu_and_ubuntu_auto(self):
        mac = "aa:bb:cc:dd:ee:ff"
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            menu = platform.grub_menu(None, mac).body.decode()
            self.assertIn('menuentry "Boot local hard disk"', menu)
            self.assertIn("[Original ISO]", menu)
            self.assertIn("/boot/grub/aa:bb:cc:dd:ee:ff/ubuntu/1.cfg", menu)
            cfg = platform.grub_ubuntu_profile(None, mac, 1).body.decode()
            self.assertIn("linux (http,10.0.0.5:8000)/files/linux/test/vmlinuz", cfg)
            self.assertIn('"ds=nocloud-net;s=http://10.0.0.5:8090/boot/seed/1/', cfg)
            self.assertIn("cloud-config-url=/dev/null", cfg)

    def test_phase6_task_logs_retry_audit_and_log_retention(self):
        import asyncio
        from types import SimpleNamespace
        mac = "aa:bb:cc:dd:ee:99"
        token, csrf = store.new_session()
        req = SimpleNamespace(cookies={"session": token}, headers={"x-csrf-token": csrf},
                              client=SimpleNamespace(host="10.0.0.2"))
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            exp = int(time.time()) + 600
            tok = platform._boot_ticket(mac, exp)
            platform.profile_script(req, 1, mac, exp, tok)
        task_list = platform.tasks(req)
        self.assertGreaterEqual(len(task_list), 1)
        tid = task_list[0]["id"]
        rep_exp = int(time.time()) + 3600
        rep_tok = platform._report_signature(tid, rep_exp)
        platform.install_report(tid, rep_exp, rep_tok, "failed", msg="diskpart_error")
        log_req = SimpleNamespace(body=lambda: asyncio.sleep(0, result=b'{"level":"warn","source":"winpe","message":"retry 1"}'))
        asyncio.run(platform.ingest_task_log(log_req, tid, rep_exp, rep_tok))
        logs_res = platform.task_logs(req, tid)
        self.assertEqual(logs_res["task"]["status"], "failed")
        self.assertEqual(logs_res["task"]["last_error"], "diskpart_error")
        self.assertTrue(any("retry 1" in x["message"] for x in logs_res["logs"]))
        retry_res = platform.retry_task(req, tid)
        self.assertEqual(retry_res["retry_count"], 1)
        self.assertEqual(retry_res["status"], "boot_requested")
        audit_list = platform.audit_logs(req)
        self.assertTrue(any(a["action"] == "task_retry" for a in audit_list))
        # Test log retention setting & purging old rows
        old_ts = int(time.time()) - 40 * 86400
        with store.connect() as db:
            db.execute("INSERT INTO pxe_boot_events(profile_id,client_mac,stage,created_at) VALUES (1,?,'installing',?)",
                       (mac, old_ts))
            db.execute("INSERT INTO audit(action,detail,created_at) VALUES ('old_action','old',?)", (old_ts,))
        ret_req = SimpleNamespace(cookies=req.cookies, headers=req.headers,
                                  json=lambda: asyncio.sleep(0, result={"days": 7}))
        res = asyncio.run(platform.set_log_retention(ret_req))
        self.assertEqual(res["days"], 7)
        self.assertGreaterEqual(res["purged"]["events"], 1)
        self.assertGreaterEqual(res["purged"]["audit"], 1)
        self.assertEqual(platform._get_retention_days(), 7)

    def test_uefi_windows_skips_duplicate_ipxe_menu(self):
        from types import SimpleNamespace
        mac = "aa:bb:cc:dd:ee:77"
        token, csrf = store.new_session()
        req = SimpleNamespace(cookies={"session": token}, headers={"x-csrf-token": csrf},
                              client=SimpleNamespace(host="10.0.0.2"))
        platform.set_boot_password_enabled(req, platform.PxeSwitch(enabled=False), csrf)
        with patch.dict(os.environ, {"PXE_PUBLIC_URL": "http://10.0.0.5:8090", "PXE_FILES_URL": "http://10.0.0.5:8000"}):
            platform._set_pending_uefi_target(mac, "i3")
            direct = platform.start_menu(None, mac)
            self.assertIn("/boot/entry/i3.ipxe?mac=", direct)
            self.assertNotIn("menu Pxe Server", direct)
            # Consumed once; next call shows normal start menu
            normal = platform.start_menu(None, mac)
            self.assertIn("menu Pxe Server", normal)

    def test_storage_validation_and_wim_share_sync(self):
        self.assertEqual(platform._validate_storage_target("local", "/mnt/disk2/ppp"), "/mnt/disk2/ppp")
        self.assertEqual(platform._validate_storage_target("smb", "//10.10.10.20/isos"), "//10.10.10.20/isos")
        self.assertEqual(platform._validate_storage_target("nfs", "10.10.10.20:/export/isos"), "10.10.10.20:/export/isos")
        with self.assertRaises(Exception):
            platform._validate_storage_target("local", "/etc/ppp")
        with self.assertRaises(Exception):
            platform._validate_storage_target("smb", "http://bad")
        with self.assertRaises(Exception):
            platform._validate_storage_target("nfs", "/no-host")
        # Verify WIM share symlink creation
        wim_file = platform.IMAGES / "abc123.wim"
        wim_file.write_bytes(b"MSWIM\x00\x00\x00" + b"\x00" * 64)
        with store.connect() as db:
            db.execute("""INSERT INTO pxe_images(name,kind,path,sha256,size,wim_path,created_at)
                VALUES ('Win10_Custom.wim','wim','images/abc123.wim','abc123',72,'images/abc123.wim',1)""")
        platform._sync_wim_share()
        link = platform.WIM_SHARE / "Win10_Custom.wim"
        self.assertTrue(link.is_symlink())
        self.assertTrue(link.resolve().is_file())


if __name__ == "__main__":
    unittest.main()
