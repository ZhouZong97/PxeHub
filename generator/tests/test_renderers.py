import unittest
from xml.etree import ElementTree as ET

import yaml

from app import renderers, windows_catalog


class RendererTests(unittest.TestCase):
    def test_windows_disk_and_xml_escaping(self):
        import base64
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "1",
                "hostname": "lab-1", "username": "Admin", "image_index": "2",
                "windows_password": "a<&b", "windows_display_name": "Ops <&> Admin"}
        _, content, _ = renderers.output(plan)
        root = ET.fromstring(content)
        self.assertIn(b"Ops &lt;&amp;&gt; Admin", content)
        self.assertEqual(root.findtext(".//{*}InstallTo/{*}DiskID"), "1")
        # Default recovery_mb=0 omits Recovery partition (EFI=1, MSR=2, Windows=3)
        self.assertEqual(root.findtext(".//{*}InstallTo/{*}PartitionID"), "3")
        # Both AdministratorPassword and LocalAccount are written (Base64 encoded) for non-administrator username
        self.assertEqual(root.findtext(".//{*}AdministratorPassword/{*}PlainText"), "false")
        self.assertEqual(
            base64.b64decode(root.findtext(".//{*}AdministratorPassword/{*}Value")).decode("utf-16le"),
            "a<&bAdministratorPassword",
        )
        self.assertEqual(root.findtext(".//{*}LocalAccount/{*}Name"), "Admin")
        # When recovery_mb > 0, Recovery partition is created (EFI=1, MSR=2, Recovery=3, Windows=4)
        _, content_rec, _ = renderers.output({**plan, "recovery_mb": "750"})
        root_rec = ET.fromstring(content_rec)
        self.assertEqual(root_rec.findtext(".//{*}InstallTo/{*}PartitionID"), "4")

    def test_windows_time_name_network_and_removed_serial(self):
        tname = renderers.time_computer_name("PC-")
        self.assertTrue(tname.startswith("PC-"))
        self.assertEqual(len(tname), 15)
        base_plan = {
            "system": "windows_server", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
            "hostname": tname, "username": "zhou", "image_index": "2",
            "windows_password": "StrongPassword123!", "windows_auto_logon": True,
            "windows_product_key_preset": "auto", "windows_edition": "server2022_standard",
            "computer_name_mode": "time", "computer_name_prefix": "PC-",
            "windows_network_mode": "static", "windows_static_address": "10.10.10.99/24",
            "windows_gateway": "10.10.10.1", "windows_dns": "10.10.10.1,223.5.5.5",
            "windows_disable_ipv6": True, "windows_driver_ids": [1],
        }
        self.assertEqual(renderers.validate(base_plan), [])
        pr_name = renderers.pure_random_computer_name()
        self.assertEqual(len(pr_name), 12)
        self.assertTrue(pr_name[0].isalpha())
        self.assertEqual(renderers.validate({**base_plan, "computer_name_mode": "pure_random", "computer_name_prefix": "", "hostname": pr_name}), [])
        self.assertTrue(renderers.validate({**base_plan, "computer_name_mode": "random", "computer_name_prefix": ""}))
        self.assertTrue(renderers.validate({**base_plan, "computer_name_mode": "serial"}))
        self.assertTrue(renderers.validate({**base_plan, "computer_name_prefix": "LONG-"}))
        self.assertTrue(renderers.validate({**base_plan, "recovery_mb": "200"}))
        xml_bytes = renderers.render_windows(base_plan, for_wim=True)
        root = ET.fromstring(xml_bytes)
        self.assertEqual(root.findtext(".//{*}LocalAccount/{*}Name"), "zhou")
        import base64
        self.assertEqual(root.findtext(".//{*}AdministratorPassword/{*}PlainText"), "false")
        decoded_pw = base64.b64decode(root.findtext(".//{*}AdministratorPassword/{*}Value")).decode("utf-16le")
        self.assertEqual(decoded_pw, "StrongPassword123!AdministratorPassword")
        cmds = [c.text for c in root.findall(".//{*}FirstLogonCommands//{*}CommandLine")]
        self.assertTrue(any("post-install.ps1" in c for c in cmds))
        self.assertTrue(all(len(c) <= 259 for c in cmds))
        post_ps = renderers.render_windows_post_ps(base_plan)
        self.assertIn("New-NetIPAddress", post_ps)
        self.assertIn("ms_tcpip6", post_ps)

    def test_ubuntu_mirror_packages_and_nocloud(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/nvme0n1",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "mirror": "tsinghua",
                "packages": ["docker.io", "net-tools"]}
        filename, data, content_type = renderers.download(plan)
        self.assertEqual(filename, "ubuntu-autoinstall.yaml")
        self.assertIn("utf-8", content_type)
        self.assertTrue(data.startswith(b"#cloud-config\n"))
        config = yaml.safe_load(data)["autoinstall"]
        self.assertNotIn("packages", config)
        self.assertIn("docker.io net-tools", config["user-data"]["runcmd"][0])
        self.assertIn("tsinghua", config["apt"]["mirror-selection"]["primary"][0]["uri"])
        self.assertEqual(config["apt"]["fallback"], "offline-install")
        self.assertEqual(config["storage"]["layout"]["match"]["path"], "/dev/nvme0n1")

    def test_ubuntu_default_sources_ssh_and_static_network(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/sda",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "packages": [],
                "ubuntu_version": "26.04", "iso_name": "ubuntu-26.04.1-live-server-amd64.iso",
                "ubuntu_network_mode": "static", "ubuntu_network_interface": "ens18",
                "ubuntu_static_address": "10.10.10.120/24", "ubuntu_gateway": "10.10.10.1",
                "ubuntu_dns": "10.10.10.1,1.1.1.1"}
        config = yaml.safe_load(renderers.output(plan)[1])["autoinstall"]
        self.assertTrue(config["ssh"]["install-server"])
        self.assertNotIn("user-data", config)
        self.assertEqual(config["network"]["ethernets"]["ens18"]["addresses"], ["10.10.10.120/24"])
        self.assertIn("mirrors.tuna.tsinghua.edu.cn", config["apt"]["mirror-selection"]["primary"][0]["uri"])
        sources = config["apt"]["sources_list"]
        self.assertIn("Types: deb deb-src", sources)
        self.assertIn("URIs: http://security.ubuntu.com/ubuntu/", sources)
        self.assertNotIn("$RELEASE-proposed", sources)

    def test_ubuntu_apt_options_and_release_mismatch(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/sda",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "packages": [],
                "ubuntu_version": "24.04", "mirror": "tsinghua", "ubuntu_source_enabled": False,
                "ubuntu_security_mirror": True, "ubuntu_proposed": True}
        config = yaml.safe_load(renderers.output(plan)[1])["autoinstall"]
        sources = config["apt"]["sources_list"]
        self.assertIn("Types: deb\n", sources)
        self.assertNotIn("deb-src", sources)
        self.assertIn("$RELEASE-proposed", sources)
        self.assertNotIn("security.ubuntu.com", sources)
        plan["iso_name"] = "ubuntu-26.04.1-live-server-amd64.iso"
        self.assertTrue(any("ISO 文件名" in error for error in renderers.validate(plan)))

    def test_ubuntu_static_address_requires_prefix_length(self):
        plan = {"system": "ubuntu", "firmware": "bios", "disk_mode": "wipe", "disk": "/dev/sda",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "packages": [],
                "ubuntu_network_mode": "static", "ubuntu_network_interface": "ens18",
                "ubuntu_static_address": "10.10.10.55", "ubuntu_gateway": "10.10.10.1",
                "ubuntu_dns": "10.10.10.1"}
        self.assertTrue(any("CIDR" in error for error in renderers.validate(plan)))
        with self.assertRaises(ValueError):
            renderers.output(plan)
        plan["ubuntu_static_address"] = "10.10.10.55/24"
        self.assertEqual(renderers.validate(plan), [])

    def test_ubuntu_custom_partition_sizes(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/sda",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "mirror": "official",
                "packages": [], "storage_layout": "custom", "efi_mb": "512", "root_gb": "40", "home_gb": "80", "swap_gb": "4"}
        _, data, _ = renderers.output(plan)
        storage = yaml.safe_load(data)["autoinstall"]["storage"]
        parts = {x["id"]: x for x in storage["config"]}
        self.assertEqual(parts["efi"]["size"], "512M")
        self.assertEqual(parts["root"]["size"], "40G")
        self.assertEqual(parts["home"]["size"], "80G")
        self.assertEqual(storage["swap"]["size"], "4G")

    def test_interactive_disk_mode_is_rejected(self):
        plan = {"system": "windows10", "firmware": "bios", "disk_mode": "interactive",
                "hostname": "lab-1", "username": "Admin", "image_index": "1", "windows_password": "secret"}
        self.assertTrue(any("自动清空指定磁盘" in e for e in renderers.validate(plan)))

    def test_standalone_windows_long_post_ps_stays_within_259_chars(self):
        long_ps = "\n".join(f'Write-Output "Step {i} configuring system"' for i in range(15))
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "lab-1", "username": "Admin", "image_index": "1", "windows_password": "secret",
                "windows_auto_logon": True, "windows_post_ps": long_ps}
        self.assertEqual(renderers.validate(plan), [])
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        cmds = [el.text for el in root.findall(".//{*}FirstLogonCommands//{*}CommandLine") if el.text]
        self.assertGreater(len(cmds), 2)
        for cmd in cmds:
            self.assertLessEqual(len(cmd), 259)

    def test_windows_advanced_oobe_and_image_name(self):
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "lab-1", "username": "Admin", "windows_password": "secret123",
                "windows_image_mode": "name", "windows_image_name": "Windows 11 Pro",
                "windows_locale": "zh-CN", "windows_keyboard": "en-US",
                "windows_product_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE",
                "windows_auto_logon": True, "windows_first_logon": "cmd /c echo ready"}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        self.assertEqual(root.findtext(".//{*}MetaData/{*}Key"), "/IMAGE/NAME")
        self.assertEqual(root.findtext(".//{*}MetaData/{*}Value"), "Windows 11 Pro")
        self.assertEqual(root.findtext(".//{*}OOBE/{*}HideOnlineAccountScreens"), "true")
        self.assertEqual(root.findtext(".//{*}AutoLogon/{*}LogonCount"), "1")
        self.assertEqual(root.findtext(".//{*}FirstLogonCommands/{*}SynchronousCommand/{*}CommandLine"), "cmd /c echo ready")

    def test_windows_domain_and_desktop_settings(self):
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "PC-ABC123", "username": "administrator", "image_index": "1",
                "windows_password": "local-secret", "windows_auto_logon": True, "join_domain": True,
                "domain_name": "corp.example.com", "domain_user": "joiner", "domain_password": "domain-secret",
                "windows_start_layout": "minimal", "windows_taskbar_search": "hide",
                "windows_taskbar_align": "left", "windows_remove_apps": ["Microsoft.BingNews"]}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        self.assertEqual(root.findtext(".//{*}Identification/{*}JoinDomain"), "corp.example.com")
        self.assertEqual(root.findtext(".//{*}Credentials/{*}Password"), "domain-secret")
        commands = [node.text for node in root.findall(".//{*}RunSynchronousCommand/{*}Path")]
        self.assertTrue(all(len(command) <= 259 for command in commands))
        self.assertTrue(any("LayoutModification.json" in command for command in commands))
        self.assertTrue(any("Microsoft.BingNews" in command for command in commands))
        self.assertIn("TaskbarAl", data.decode())

    def test_server_rejects_client_app_removal_and_omits_specialize_commands(self):
        plan = {"system": "windows_server", "firmware": "bios", "disk_mode": "wipe", "disk": "0",
                "hostname": "SERVER-01", "username": "administrator", "image_index": "2",
                "windows_password": "local-secret", "windows_auto_logon": True,
                "windows_remove_apps": ["Microsoft.BingNews"]}
        self.assertTrue(any("Windows Server" in error for error in renderers.validate(plan)))
        self.assertIsNone(ET.fromstring(renderers.render_windows(plan)).find(".//{*}RunSynchronousCommand"))

    def test_builtin_administrator_uses_existing_account(self):
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "PC-123", "username": "administrator", "image_index": "1",
                "windows_password": "local-secret", "windows_auto_logon": True}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        import base64
        self.assertEqual(root.findtext(".//{*}AdministratorPassword/{*}PlainText"), "false")
        self.assertEqual(
            base64.b64decode(root.findtext(".//{*}AdministratorPassword/{*}Value")).decode("utf-16le"),
            "local-secretAdministratorPassword",
        )
        self.assertIsNone(root.find(".//{*}LocalAccount"))
        self.assertEqual(root.findtext(".//{*}AutoLogon/{*}Username"), "administrator")
        self.assertEqual(root.findtext(".//{*}InputLocale"), "zh-CN")

    def test_builtin_administrator_requires_first_logon(self):
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "PC-123", "username": "administrator", "image_index": "1",
                "windows_password": "local-secret", "windows_auto_logon": False}
        self.assertTrue(any("Administrator" in e for e in renderers.validate(plan)))

    def test_server_manual_setup_key(self):
        plan = {"system": "windows_server", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "SERVER-01", "username": "administrator", "image_index": "2",
                "windows_password": "local-secret", "windows_auto_logon": True,
                "windows_product_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE"}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        self.assertEqual(root.findtext(".//{*}UserData/{*}ProductKey/{*}Key"),
                         "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE")

    def test_server_without_key_requests_interactive_key_page(self):
        plan = {"system": "windows_server", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "SERVER-01", "username": "administrator", "image_index": "2",
                "windows_password": "local-secret", "windows_auto_logon": True}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        self.assertEqual(root.findtext(".//{*}UserData/{*}ProductKey/{*}Key"),
                         "00000-00000-00000-00000-00000")
        self.assertEqual(root.findtext(".//{*}UserData/{*}ProductKey/{*}WillShowUI"), "Always")

    def test_server_auto_edition_key_is_unattended(self):
        plan = {"system": "windows_server", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "SERVER-01", "username": "administrator", "image_index": "2",
                "windows_password": "local-secret", "windows_auto_logon": True,
                "windows_product_key_preset": "auto", "windows_edition": "server2022_standard"}
        _, data, _ = renderers.output(plan)
        root = ET.fromstring(data)
        self.assertEqual(root.findtext(".//{*}UserData/{*}ProductKey/{*}Key"),
                         "VDYBN-27WPP-V4HQT-9VMD4-VMK7H")
        self.assertEqual(root.findtext(".//{*}UserData/{*}ProductKey/{*}WillShowUI"), "Never")

    def test_auto_edition_rejects_other_system(self):
        plan = {"system": "windows_server", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "SERVER-01", "username": "administrator", "image_index": "2",
                "windows_password": "local-secret", "windows_auto_logon": True,
                "windows_product_key_preset": "auto", "windows_edition": "windows11_pro"}
        self.assertTrue(any("具体版本" in e for e in renderers.validate(plan)))
        self.assertEqual(len(windows_catalog.BY_SYSTEM["windows10"]), 13)
        self.assertEqual(len(windows_catalog.BY_SYSTEM["windows11"]), 13)

    def test_windows_name_length_guard(self):
        plan = {"system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
                "hostname": "PREFIX-1234567890", "username": "administrator", "image_index": "1",
                "windows_password": "secret", "computer_name_mode": "time", "computer_name_prefix": "PREFIX-"}
        self.assertTrue(any("15" in e for e in renderers.validate(plan)))

    def test_never_guess_disk(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample", "mirror": "official", "packages": []}
        self.assertTrue(renderers.validate(plan))

    def test_bios_windows_marks_system_partition_active(self):
        plan = {"system": "windows10", "firmware": "bios", "disk_mode": "wipe", "disk": "0",
                "hostname": "lab-1", "username": "Admin", "image_index": "1", "windows_password": "secret123"}
        _, content, _ = renderers.output(plan)
        root = ET.fromstring(content)
        self.assertEqual(root.findtext(".//{*}ModifyPartition/{*}Active"), "true")
        self.assertEqual(root.findtext(".//{*}InstallTo/{*}PartitionID"), "2")
        setup = root.find('.//{*}component[@name="Microsoft-Windows-Setup"]')
        self.assertEqual([child.tag.rsplit("}", 1)[-1] for child in setup],
                         ["DiskConfiguration", "ImageInstall", "UserData"])
        disk = setup.find("./{*}DiskConfiguration")
        self.assertEqual(disk.findtext("./{*}WillShowUI"), "OnError")
        self.assertEqual(disk.findtext(".//{*}ModifyPartition[{*}PartitionID='2']/{*}Letter"), "C")

    def test_windows_driver_path_is_staged_in_winpe(self):
        plan = {"system": "windows_server", "firmware": "bios", "disk_mode": "wipe", "disk": "0",
                "hostname": "server-01", "username": "administrator", "image_index": "2",
                "windows_password": "secret", "windows_auto_logon": True,
                "windows_driver_path": r"X:\drivers"}
        self.assertEqual(renderers.validate(plan), [])
        _, content, _ = renderers.output(plan)
        root = ET.fromstring(content)
        self.assertEqual(root.findtext(".//{*}component[@name='Microsoft-Windows-PnpCustomizationsWinPE']/{*}DriverPaths/{*}PathAndCredentials/{*}Path"),
                         r"X:\drivers")
        plan["windows_driver_path"] = r"Z:\arbitrary"
        self.assertTrue(renderers.validate(plan))
        plan["windows_driver_path"] = r"X:\drivers\pack-2\amd64"
        self.assertTrue(renderers.validate(plan))

    def test_ubuntu_static_network_and_serial_match(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk_match": "serial",
                "disk": "VM-DISK-123", "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample",
                "ubuntu_network_mode": "static", "ubuntu_network_interface": "ens18",
                "ubuntu_static_address": "10.10.10.120/24", "ubuntu_gateway": "10.10.10.1",
                "ubuntu_dns": "10.10.10.1,1.1.1.1", "ubuntu_ssh_keys": "ssh-ed25519 AAAA test@host",
                "ubuntu_ssh_install": True, "packages": ["qemu-guest-agent"]}
        _, content, _ = renderers.output(plan)
        config = yaml.safe_load(content)["autoinstall"]
        self.assertEqual(config["storage"]["layout"]["match"], {"serial": "VM-DISK-123"})
        self.assertEqual(config["network"]["ethernets"]["ens18"]["addresses"], ["10.10.10.120/24"])
        self.assertEqual(config["ssh"]["authorized-keys"], ["ssh-ed25519 AAAA test@host"])
        self.assertNotIn("packages", config)
        self.assertTrue(config["ssh"]["install-server"])
        self.assertIn("qemu-guest-agent", config["user-data"]["runcmd"][0])
        self.assertNotIn("openssh-server", config["user-data"]["runcmd"][0])

    def test_custom_storage_creates_fixed_home_before_remaining_root(self):
        plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/vda",
                "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample",
                "storage_layout": "custom", "root_gb": 0, "home_gb": 20}
        _, content, _ = renderers.output(plan)
        partitions = [x for x in yaml.safe_load(content)["autoinstall"]["storage"]["config"] if x["type"] == "partition"]
        self.assertEqual([x["id"] for x in partitions], ["efi", "home", "root"])
        self.assertEqual(partitions[-1]["size"], -1)

    def test_ubuntu_disable_ipv6_in_netplan_for_static_and_dhcp(self):
        static_plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/sda",
                       "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample",
                       "ubuntu_network_mode": "static", "ubuntu_network_interface": "ens18",
                       "ubuntu_static_address": "10.10.10.55/24", "ubuntu_gateway": "10.10.10.1",
                       "ubuntu_dns": "10.10.10.1", "ubuntu_disable_ipv6": True}
        _, content, _ = renderers.output(static_plan)
        iface = yaml.safe_load(content)["autoinstall"]["network"]["ethernets"]["ens18"]
        self.assertFalse(iface["dhcp6"])
        self.assertFalse(iface["accept-ra"])
        self.assertEqual(iface["link-local"], [])

        dhcp_plan = {"system": "ubuntu", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/sda",
                     "hostname": "lab-1", "username": "admin", "password_hash": "$6$sample",
                     "ubuntu_network_mode": "dhcp", "ubuntu_disable_ipv6": True}
        _, content, _ = renderers.output(dhcp_plan)
        eth = yaml.safe_load(content)["autoinstall"]["network"]["ethernets"]["all-en"]
        self.assertEqual(eth["match"], {"name": "e*"})
        self.assertTrue(eth["dhcp4"])
        self.assertFalse(eth["dhcp6"])
        self.assertFalse(eth["accept-ra"])
        self.assertEqual(eth["link-local"], [])

        bad_plan = {**static_plan, "ubuntu_static_address": "2001:db8::55/64", "ubuntu_gateway": "2001:db8::1"}
        self.assertTrue(any("IPv6" in e for e in renderers.validate(bad_plan)))

    def test_windows_random_name_post_ps_and_wim_unattend(self):
        name = renderers.random_computer_name("PC-")
        self.assertTrue(name.startswith("PC-"))
        self.assertLessEqual(len(name), 15)
        self.assertEqual(len(renderers.random_computer_name("")), 10)  # WIN- + 6 chars
        plan = {
            "system": "windows11", "firmware": "uefi", "disk_mode": "wipe", "disk": "0",
            "computer_name_mode": "random", "computer_name_prefix": "CORP-",
            "hostname": name, "username": "admin", "image_index": "1",
            "windows_password": "StrongPassword123!", "windows_auto_logon": True,
            "windows_product_key_preset": "custom", "windows_product_key": "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE",
            "join_domain": True, "domain_name": "corp.example.com", "domain_ou": "OU=PC,DC=corp,DC=example,DC=com",
            "domain_user": "joiner", "domain_password": "JoinSecret123!",
            "windows_post_ps": "Write-Host 'Hello'\nSet-TimeZone -Id 'China Standard Time'",
        }
        self.assertEqual(renderers.validate(plan), [])
        # WIM unattend omits windowsPE, puts ProductKey in specialize, and invokes post-install.ps1
        wim_xml = renderers.render_windows(plan, for_wim=True, first_boot_callback="cmd /c curl -X POST http://cb")
        root = ET.fromstring(wim_xml)
        passes = [s.attrib["pass"] for s in root.findall("{*}settings")]
        self.assertEqual(passes, ["specialize", "oobeSystem"])
        self.assertEqual(root.findtext(".//{*}settings[@pass='specialize']//{*}ProductKey"), "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE")
        self.assertEqual(root.findtext(".//{*}JoinDomain"), "corp.example.com")
        cmds = [c.text for c in root.findall(".//{*}FirstLogonCommands//{*}CommandLine")]
        self.assertTrue(any(r"C:\Windows\Setup\Scripts\post-install.ps1" in c for c in cmds))
        self.assertIn("cmd /c curl -X POST http://cb", cmds)
        # Standalone Autounattend includes windowsPE and encoded PS1
        _, full_xml, _ = renderers.output(plan)
        full_root = ET.fromstring(full_xml)
        self.assertIn("windowsPE", [s.attrib["pass"] for s in full_root.findall("{*}settings")])
        full_cmds = [c.text for c in full_root.findall(".//{*}FirstLogonCommands//{*}CommandLine")]
        self.assertTrue(any("-EncodedCommand" in c for c in full_cmds))

    def test_centos9_kickstart_preseed_and_arch_renderers(self):
        ks_plan = {
            "system": "centos", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/nvme0n1",
            "storage_layout": "lvm", "hostname": "c9-node", "username": "ops",
            "password_hash": "$6$salt$hash", "ubuntu_network_mode": "static",
            "ubuntu_network_interface": "ens192", "ubuntu_static_address": "10.0.1.20/24",
            "ubuntu_gateway": "10.0.1.1", "ubuntu_dns": "10.0.1.1,223.5.5.5",
            "ubuntu_disable_ipv6": True, "packages": ["curl", "vim"],
            "ubuntu_first_boot": "systemctl enable --now qemu-guest-agent",
        }
        name, data, _ = renderers.output(ks_plan)
        self.assertEqual(name, "centos-ks.cfg")
        text = data.decode()
        self.assertIn("clearpart --all --initlabel --drives=nvme0n1", text)
        self.assertIn("--bootproto=static --device=ens192 --ip=10.0.1.20 --netmask=255.255.255.0", text)
        self.assertIn("--noipv6", text)
        self.assertIn("autopart --type=lvm", text)
        self.assertNotIn("reqpart --add-boot", text)
        self.assertIn("# PXEHUB_NET_REPO", text)
        self.assertIn("# PXEHUB_PRE_CALLBACK", text)

        for distro in ("debian", "kali"):
            ps_plan = {
                "system": distro, "firmware": "bios", "disk_mode": "wipe", "disk": "/dev/sda",
                "hostname": f"{distro}-01", "username": "admin", "password_hash": "$6$salt$hash",
                "mirror": "tsinghua", "ubuntu_network_mode": "static",
                "ubuntu_network_interface": "eth0", "ubuntu_static_address": "192.168.10.50/24",
                "ubuntu_gateway": "192.168.10.1", "ubuntu_dns": "192.168.10.1",
                "ubuntu_ssh_keys": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest admin@lab",
            }
            fname, pdata, _ = renderers.output(ps_plan)
            self.assertEqual(fname, f"{distro}-preseed.cfg")
            ptext = pdata.decode()
            self.assertIn("d-i netcfg/get_netmask string 255.255.255.0", ptext)
            self.assertIn("d-i mirror/https/hostname string mirrors.tuna.tsinghua.edu.cn", ptext)
            if distro == "kali":
                self.assertIn("d-i mirror/suite string kali-rolling", ptext)
            self.assertIn("# PXEHUB_EARLY_CMD", ptext)

        arch_plan = {
            "system": "arch", "firmware": "uefi", "disk_mode": "wipe", "disk": "/dev/nvme0n1",
            "hostname": "arch-01", "username": "arch", "password_hash": "$6$salt$hash",
            "mirror": "tsinghua", "packages": ["git", "docker.io"],
        }
        aname, adata, _ = renderers.output(arch_plan)
        self.assertEqual(aname, "arch-install.sh")
        atext = adata.decode()
        self.assertIn("systemctl stop reflector.service", atext)
        self.assertIn("pacstrap -K /mnt base linux linux-firmware networkmanager grub sudo efibootmgr openssh git docker", atext)
        self.assertIn("https://mirrors.tuna.tsinghua.edu.cn/archlinux/$repo/os/$arch", atext)
        self.assertIn("grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=GRUB --removable", atext)


if __name__ == "__main__":
    unittest.main()
