"""Several lamps by name: CLI parsing, per-lamp files, daemon and setup paths.

Run with: python3 -m unittest discover tests
"""
import builtins
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tuyabeacon import cloud, lamp, p2  # noqa: E402

LOCAL_KEY = b"0123456789abcdef"
BEACON_KEY = bytes(range(16))
SRC = bytes.fromhex("8001")
DST = bytes.fromhex("0002")


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "bin" / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


class ConfigHome(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        os.environ["TUYA_BEACON_HOME"] = self.folder.name

    def tearDown(self):
        del os.environ["TUYA_BEACON_HOME"]
        self.folder.cleanup()


def key_files(dst):
    return {"localkey": LOCAL_KEY.decode(), "beaconkey": BEACON_KEY.hex(), "dst": dst.hex()}


def captured_ads(dst=DST):
    off = p2.build_frame(SRC, dst, 1000, p2.OFF, LOCAL_KEY, BEACON_KEY)
    on = p2.build_frame(SRC, dst, 1001, p2.ON, LOCAL_KEY, BEACON_KEY)
    return [p2.advertisement(off), p2.advertisement(on)]


class FakeRadio:
    """Stands in for Bluetooth: scan yields queued advertisements, advertise records them."""

    frames = []
    advertised = []

    def __init__(self, *_args, **_kwargs):
        pass

    def scan(self, _seconds):
        yield from self.frames

    def advertise(self, ads):
        FakeRadio.advertised.extend(ads)


class NameTest(ConfigHome):
    def test_safe_names_are_accepted(self):
        for name in ("lamp", "kitchen", "kitchen-2", "Living_Room", "lamp1"):
            self.assertEqual(lamp.validate_name(name), name)
            self.assertTrue(lamp.lamp_file("keys", name).startswith("lamps/"))

    def test_paths_and_command_words_are_rejected(self):
        for bad in ("../outside", "a/b", "..", "", "on", "color", "capture", "login",
                    "123", "-dash", "white space", "x" * 33, "a\x00b", "kitchen\n"):
            with self.assertRaises(ValueError, msg=bad):
                lamp.lamp_file("keys", bad)

    def test_lamp_file_is_per_lamp(self):
        self.assertEqual(lamp.lamp_file("state", "kitchen"), "lamps/kitchen/state.json")
        self.assertEqual(lamp.lamp_file("state"), "lamps/lamp/state.json")


class CommandParsingTest(unittest.TestCase):
    def test_default_and_named_commands(self):
        self.assertEqual(lamp.parse_command(["on"]), ("lamp", "on", None))
        self.assertEqual(lamp.parse_command(["off"]), ("lamp", "off", None))
        self.assertEqual(lamp.parse_command(["bright", "50"]), ("lamp", "bright", "50"))
        self.assertEqual(lamp.parse_command(["kitchen", "on"]), ("kitchen", "on", None))
        self.assertEqual(lamp.parse_command(["kitchen", "bright", "40"]), ("kitchen", "bright", "40"))
        self.assertEqual(lamp.parse_command(["kitchen", "color", "purple"]),
                         ("kitchen", "color", "purple"))
        self.assertEqual(lamp.parse_command(["white"]), ("lamp", "white", None))
        self.assertEqual(lamp.parse_command(["kitchen", "white", "80"]),
                         ("kitchen", "white", "80"))

    def test_typo_is_quoted_whole(self):
        with self.assertRaisesRegex(ValueError, "brigth 50"):
            lamp.parse_command(["brigth", "50"])

    def test_bad_command_lines(self):
        for args in ([], ["kitchen"], ["kitchen", "dance"], ["dance"], ["../x", "on"],
                     ["kitchen", "on", "extra"], ["kitchen", "bright", "40", "more"]):
            with self.assertRaises(ValueError, msg=args):
                lamp.parse_command(args)


class RunIsolationTest(ConfigHome):
    def test_each_lamp_gets_its_own_node_and_state(self):
        lamp.write_json(lamp.lamp_file("keys"), key_files(bytes.fromhex("0002")), private=True)
        lamp.write_json(lamp.lamp_file("keys", "kitchen"), key_files(bytes.fromhex("0003")), private=True)

        FakeRadio.advertised = []
        radio = FakeRadio()
        kitchen = lamp.run_args(["kitchen", "on"], radio=radio)
        self.assertTrue(kitchen["on"])

        [ad] = FakeRadio.advertised
        frame = p2.find_frame(ad)
        decoded = p2.parse_frame(frame, LOCAL_KEY, BEACON_KEY)
        self.assertEqual(decoded["dst"], bytes.fromhex("0003"))
        self.assertEqual(p2.dp_parse(decoded["payload"]), [(1, p2.DP_BOOL, b"\x01")])
        self.assertEqual(lamp.read_json(lamp.lamp_file("state", "kitchen"))["on"], True)
        self.assertIsNone(lamp.read_json(lamp.lamp_file("state")))

        FakeRadio.advertised = []
        default = lamp.run("off", radio=FakeRadio())
        self.assertFalse(default["on"])
        [ad] = FakeRadio.advertised
        decoded = p2.parse_frame(p2.find_frame(ad), LOCAL_KEY, BEACON_KEY)
        self.assertEqual(decoded["dst"], bytes.fromhex("0002"))
        self.assertEqual(lamp.read_json(lamp.lamp_file("state"))["on"], False)
        self.assertEqual(lamp.read_json(lamp.lamp_file("state", "kitchen"))["on"], True)


class DaemonNameTest(ConfigHome):
    def test_lampd_passes_the_name_to_lamp(self):
        lampd = load_script("lampd")
        calls = []
        original = lamp.run

        def record(cmd, arg=None, radio=None, name=lamp.DEFAULT_LAMP):
            calls.append((name, cmd, arg))
            return {}

        try:
            lamp.run = record
            self.assertEqual(lampd.handle("kitchen bright 50"), "ok kitchen bright 50")
            self.assertEqual(lampd.handle("off"), "ok off")
            self.assertEqual(calls, [("kitchen", "bright", "50"), ("lamp", "off", None)])
            for line in ("kitchen", "kitchen dance", "../x on", "a b c d"):
                self.assertTrue(lampd.handle(line).startswith("error: "), line)
        finally:
            lamp.run = original


class SetupCliTest(ConfigHome):
    def setUp(self):
        super().setUp()
        self.tuya_beacon = load_script("tuya-beacon")
        self.original_radio = self.tuya_beacon.Radio
        self.original_sdk = self.tuya_beacon.ensure_sdk
        FakeRadio.frames = captured_ads()
        self.tuya_beacon.Radio = FakeRadio
        self.tuya_beacon.ensure_sdk = lambda _args: None   # never call pip in tests
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        self.tuya_beacon.Radio = self.original_radio
        self.tuya_beacon.ensure_sdk = self.original_sdk
        super().tearDown()

    def test_capture_and_derive_only_touch_the_named_lamp(self):
        self.tuya_beacon.main(["capture", "kitchen"])
        self.assertIsNotNone(lamp.read_json(lamp.lamp_file("capture", "kitchen")))
        self.assertIsNone(lamp.read_json(lamp.lamp_file("capture")))

        self.tuya_beacon.main(["derive", "kitchen", LOCAL_KEY.decode()])
        self.assertEqual(lamp.load_keys("kitchen"), (LOCAL_KEY, BEACON_KEY, DST))
        self.assertFalse((Path(self.folder.name) / "lamps" / "lamp" / "keys.json").exists())

    def test_capture_does_not_mix_two_lamps(self):
        bedroom, kitchen = captured_ads(), captured_ads(bytes.fromhex("0003"))
        FakeRadio.frames = [bedroom[0], kitchen[1]]
        with self.assertRaises(SystemExit):
            self.tuya_beacon.main(["capture", "kitchen"])
        FakeRadio.frames = [bedroom[0], *kitchen]
        self.tuya_beacon.main(["capture", "kitchen"])
        self.assertEqual(lamp.read_json(lamp.lamp_file("capture", "kitchen"))["on"][6:10], "0003")

    def test_capture_warns_about_a_lamp_that_already_has_a_name(self):
        lamp.write_json(lamp.lamp_file("keys", "bedroom"), key_files(bytes.fromhex("0002")), private=True)
        backup = Path(self.folder.name) / "lamps" / "bedroom.bak"   # a copied folder is not a lamp
        shutil.copytree(backup.with_name("bedroom"), backup)
        for name, node, warned in (("kitchen", "0002", True), ("kitchen", "0003", False), ("bedroom", "0002", False)):
            FakeRadio.frames = captured_ads(bytes.fromhex(node))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.tuya_beacon.main(["capture", name])
            self.assertEqual("Warning" in out.getvalue(), warned, (name, node))

    def test_name_and_seconds_reach_each_command(self):
        with mock.patch.object(self.tuya_beacon, "capture") as capture, \
                mock.patch.object(self.tuya_beacon, "sniff") as sniff, \
                mock.patch.object(lamp, "run") as run:
            self.tuya_beacon.main(["capture", "kitchen", "5"])
            self.tuya_beacon.main(["sniff", "kitchen", "5"])
            self.tuya_beacon.main(["kitchen", "bright", "40"])
        capture.assert_called_once_with("kitchen", 5)
        sniff.assert_called_once_with("kitchen", 5)
        run.assert_called_once_with("bright", "40", name="kitchen")

    def test_derive_saved_key_and_old_single_key_form(self):
        self.tuya_beacon.main(["capture", "kitchen"])
        lamp.write_json(lamp.lamp_file("localkey", "kitchen"),
                        {"localkey": LOCAL_KEY.decode()}, private=True)
        self.tuya_beacon.main(["derive", "kitchen"])
        self.assertEqual(lamp.load_keys("kitchen"), (LOCAL_KEY, BEACON_KEY, DST))

        # `derive <localKey>` (docs/local-key.md) still means the default lamp.
        FakeRadio.frames = captured_ads()
        self.tuya_beacon.main(["capture"])
        self.tuya_beacon.main(["derive", LOCAL_KEY.decode()])
        self.assertEqual(lamp.load_keys(), (LOCAL_KEY, BEACON_KEY, DST))

    @unittest.skipIf(os.geteuid() == 0, "login refuses to run as root")
    def test_login_saves_keys_for_the_named_lamp(self):
        self.tuya_beacon.main(["capture", "kitchen"])
        original = cloud.account_keys
        cloud.account_keys = lambda _code: [("Other", "dj", "x" * 16),
                                            ("Kitchen Lamp", "dj", LOCAL_KEY.decode())]
        try:
            self.tuya_beacon.main(["login", "kitchen", "user-code"])
        finally:
            cloud.account_keys = original
        self.assertEqual(lamp.load_keys("kitchen"), (LOCAL_KEY, BEACON_KEY, DST))
        self.assertFalse((Path(self.folder.name) / "lamps" / "lamp").exists())

    @unittest.skipIf(os.geteuid() == 0, "login refuses to run as root")
    def test_login_without_capture_saves_named_localkey(self):
        original = cloud.account_keys
        cloud.account_keys = lambda _code: [("First", "dj", "a" * 16),
                                            ("Second", "dj", "b" * 16)]
        original_input = builtins.input
        builtins.input = lambda _prompt="": "2"
        try:
            self.tuya_beacon.main(["login", "den", "user-code"])
        finally:
            cloud.account_keys = original
            builtins.input = original_input
        saved = lamp.read_json(lamp.lamp_file("localkey", "den"))
        self.assertEqual(saved, {"localkey": "b" * 16})


class SetupArgParsingTest(ConfigHome):
    def test_timed_args(self):
        module = load_script("tuya-beacon")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.parse_timed([], "u"), ("lamp", None))
            self.assertEqual(module.parse_timed(["30"], "u"), ("lamp", 30))
            self.assertEqual(module.parse_timed(["kitchen"], "u"), ("kitchen", None))
            self.assertEqual(module.parse_timed(["kitchen", "30"], "u"), ("kitchen", 30))
            self.assertEqual(module.parse_timed(["30", "kitchen"], "u"), ("kitchen", 30))
            with self.assertRaises(SystemExit):
                module.parse_timed(["kitchen", "den", "30"], "u")
            with self.assertRaises(SystemExit):
                module.parse_timed(["30", "40"], "u")
            with self.assertRaises(ValueError):
                module.parse_timed(["../x"], "u")

    def test_login_and_derive_args(self):
        module = load_script("tuya-beacon")
        self.assertEqual(module.parse_login([]), ("lamp", None))
        for old_form in ("ab12Cde", "1234567"):   # a user code is not taken for a new lamp
            with self.assertRaises(SystemExit) as stop:
                module.parse_login([old_form])
            self.assertIn("capture <name>", str(stop.exception))
            self.assertIn(f"login lamp {old_form}", str(stop.exception))
        (Path(self.folder.name) / "lamps" / "kitchen").mkdir(parents=True)
        self.assertEqual(module.parse_login(["kitchen"]), ("kitchen", None))
        self.assertEqual(module.parse_login(["kitchen", "code"]), ("kitchen", "code"))
        with self.assertRaises(SystemExit):
            module.parse_login(["a", "b", "c"])
        self.assertEqual(module.parse_derive([]), ("lamp", None))
        self.assertEqual(module.parse_derive(["kitchen", "key"]), ("kitchen", "key"))
        self.assertEqual(module.parse_derive(["kitchen"]), ("kitchen", None))
        self.assertEqual(module.parse_derive(["0123456789abcdef"]), ("lamp", "0123456789abcdef"))
        with self.assertRaises(SystemExit):
            module.parse_derive(["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
