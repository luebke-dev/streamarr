"""Disposable player homes. No account or running game is needed."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import ludusavi
import save_files
from player_saves import handle
from save_files import SaveError


class PlayerSaves(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.one, self.two, self.game = (str(uuid4()) for _ in range(3))
        self.target = {"title": "Example", "emulator": "libretro", "folders": ["saves", "states"]}
        for player in self.one, self.two:
            self.slot(player).parent.mkdir(parents=True)
            self.slot(player).write_text(player)

    def home(self, player):
        return self.root / "apps_state" / player / f"{player}-{self.game}"

    def slot(self, player):
        return self.home(player) / "saves" / "test.srm"

    def run_action(self, action, player=None, **data):
        user = player or self.one
        return handle(self.root, dict(
            owner=user, game=self.game, app=f"{user}-{self.game}",
            target=self.target, action=action,
        ) | data)

    def fake_export(self):
        def export(home, paths, work):
            folder = work / "files"
            for name in paths:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(home / name, folder / name)
            return folder
        self.enterContext(patch.object(ludusavi, "export", export))

    def test_runner_folders_require_a_per_game_home_and_cannot_escape(self):
        for folder in ("", "user", "..", "/saves", "data/../saves", "data//saves", ".ssh/saves"):
            with self.subTest(folder=folder), self.assertRaisesRegex(SaveError, "unsafe_path"):
                self.run_action("backup", target={"folders": [folder]})
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("backup", app=f"{self.one}-store")
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("settings", target={"store": "steam", "folders": ["saves"]})
        (self.home(self.one) / "states").symlink_to(self.home(self.two) / "saves")
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("backup")

    def test_no_folder_fallback_on_ludusavi_or_storage_error(self):
        self.target = {"title": "Example", "folders": ["saves"]}
        for error in ("discovery_failed", "limit", "unsafe_path"):
            with patch.object(ludusavi, "_paths", side_effect=SaveError(error)):
                with self.assertRaisesRegex(SaveError, error):
                    self.run_action("backup")

    @unittest.skipUnless(os.environ.get("TEST_LUDUSAVI"), "Set TEST_LUDUSAVI to the pinned bundle")
    def test_real_runner_manifest_and_unknown_title_fallback(self):
        bundle = Path(os.environ["TEST_LUDUSAVI"]).resolve()
        for attr, name in (("BINARY", "ludusavi"), ("MANIFEST", "manifest.yaml")):
            self.enterContext(patch.object(ludusavi, attr, bundle / name))
        for target, folder, filename in (
            ({"emulator": "libretro", "title": "Example"}, "saves", "test.srm"),
            ({"emulator": "libretro", "title": "Example PS3"},
             "system/rpcs3/dev_hdd0/home/{user_id}/savedata", "Example/PARAM.SFO"),
            ({"emulator": "libretro", "title": "Example PS4"},
             "system/shadPS4/home/{user_id}/savedata", "Example/slot.bin"),
            ({"emulator": "emulator", "title": "Example PS5"}, "_SaveData", "Game/Slot/1/save.dat"),
            ({"title": "Unknown test title 39884722"}, "game/Saved Games", "slot.sav"),
        ):
            self.target = dict(target, folders=[folder])
            slot = self.home(self.one) / folder.replace("{user_id}", "00000001") / filename
            slot.parent.mkdir(parents=True, exist_ok=True)
            slot.write_bytes(b"progress")
            for excluded in ("login.txt", "game.rom", "other.exe"):
                (slot.parent / excluded).write_bytes(b"skip")
            result = self.run_action("backup")
            self.assertEqual("runner", result["last"]["method"])
            self.assertEqual(1, result["versions"][0]["files"])
            version = result["saved"]
            slot.unlink()
            preview = self.run_action("preview", version=version)["preview"]
            self.run_action("restore", confirmed=True, version=version, revision=preview["revision"])
            self.assertEqual(b"progress", slot.read_bytes())
            self.target = {"title": "Example", "emulator": "emulator", "folders": ["other/saves"]}
            with self.assertRaisesRegex(SaveError, "unrecognized"):
                self.run_action("preview", version=version)

    def test_native_console_profiles_survive_manual_and_automatic_restore(self):
        self.fake_export()
        old = self.run_action("backup")["saved"]
        for directory, profile in (
            ("system/rpcs3/dev_hdd0/home", "00000001"),
            ("system/shadPS4/home", "1000"),
        ):
            with self.subTest(directory=directory):
                self.target["folders"] = ["saves", "states", directory + "/{user_id}/savedata"]
                self.run_action("preview", version=old)
                self.run_action("settings", automatic=True, keep=10)
                slot = Path(directory) / profile / "savedata" / "Example"
                for player in self.one, self.two:
                    dest = self.home(player) / slot
                    dest.mkdir(parents=True)
                    (dest / "PARAM.SFO").write_text(player)
                    (dest / "game.bin").write_text(player)
                    (dest / "password.txt").write_text("private")
                    (dest / "update.pup").write_text("firmware")
                users = self.home(self.one) / directory
                for other in ("named/savedata/slot", profile + "/settings/slot"):
                    (users / other).parent.mkdir(parents=True)
                    (users / other).write_text("private")
                snap = self.run_action("after_exit")
                self.assertEqual(3, snap["versions"][0]["files"])
                version = snap["saved"]
                first = self.home(self.one) / slot
                (first / "game.bin").unlink()
                (first / "PARAM.SFO").write_text("new")
                preview = self.run_action("preview", version=version)["preview"]
                self.assertEqual(1, preview["added"])
                self.assertEqual(1, preview["replaced"])
                self.run_action("restore", confirmed=True, version=version, revision=preview["revision"])
                for player in self.one, self.two:
                    for name in ("game.bin", "PARAM.SFO"):
                        self.assertEqual((self.home(player) / slot / name).read_text(), player)
                self.assertEqual("firmware", (first / "update.pup").read_text())

    def test_native_saves_reject_links_and_untrusted_patterns(self):
        prefix = "system/shadPS4/home"
        for path in ("../home/{user_id}/savedata", "system/{user_id}/saves",
                     "system/home/{user_id}/savedata", "system/*/home/{user_id}/savedata"):
            self.target["folders"] = [path]
            with self.assertRaisesRegex(SaveError, "unsafe_path"):
                self.run_action("backup")
        self.target["folders"] = [prefix + "/{user_id}/savedata"]
        users = self.home(self.one) / prefix
        users.mkdir(parents=True)
        (users / "1000").symlink_to(self.home(self.two))
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("backup")

    def test_two_players_share_one_game_not_their_saves(self):
        self.fake_export()
        shared = self.root / "games"
        shared.mkdir()
        (shared / "game.bin").write_bytes(b"shared installation")
        for player in self.one, self.two:
            (self.home(player) / "games").symlink_to(shared)
        secure = self.slot(self.one).with_name("credentials.srm")
        secure.write_bytes(b"private")
        first = self.run_action("backup")
        self.assertEqual(len(self.one), first["bytes"])
        self.assertEqual([], self.run_action("status", self.two)["versions"])
        self.assertNotIn(self.one, json.dumps(first))
        version = first["saved"]
        with self.assertRaisesRegex(SaveError, "not_found"):
            self.run_action("preview", self.two, version=version)
        self.slot(self.one).write_bytes(b"oops")
        review = self.run_action("preview", version=version)["preview"]
        self.assertEqual(review["replaced"], 1)
        args = {"version": version, "revision": review["revision"]}
        with self.assertRaisesRegex(SaveError, "confirmation"):
            self.run_action("restore", **args)
        with self.assertRaisesRegex(SaveError, "busy"):
            self.run_action("restore", **args, confirmed=True, busy=True)
        self.assertEqual(b"oops", self.slot(self.one).read_bytes())
        response = self.run_action("restore", confirmed=True, **args)
        self.assertEqual(response["versions"][0]["kind"], "safety")
        self.assertEqual(self.one, self.slot(self.one).read_text())
        self.assertEqual(self.two, self.slot(self.two).read_text())
        self.assertEqual(b"private", secure.read_bytes())
        undo = self.run_action("preview", version=response["safety"])["preview"]
        self.run_action("restore", confirmed=True, version=undo["version"], revision=undo["revision"])
        self.assertEqual(b"oops", self.slot(self.one).read_bytes())

    def test_settings_exit_and_retention_are_per_player(self):
        self.fake_export()
        self.assertEqual({}, self.run_action("after_exit"))
        self.run_action("settings", automatic=True, keep=2, busy=True)
        first = self.run_action("after_exit")
        self.assertEqual("automatic", first["versions"][0]["kind"])
        self.assertEqual(first["saved"], self.run_action("backup")["saved"])
        for n in range(3):
            self.slot(self.one).write_text(str(n))
            status = self.run_action("after_exit")
        self.assertEqual(len(status["versions"]), 2)
        self.assertEqual(status["bytes"], 2)
        self.assertNotIn(first["saved"], json.dumps(status))
        self.assertFalse(self.run_action("status", self.two)["automatic"])
        with self.assertRaisesRegex(SaveError, "invalid"):
            self.run_action("settings", automatic=True, keep=1)
        self.slot(self.one).unlink()
        with self.assertRaisesRegex(SaveError, "empty"):
            self.run_action("after_exit")
        self.assertEqual("empty", self.run_action("status")["last"]["error"])

    def test_restore_deleted_slot_does_not_remove_new_slots(self):
        self.fake_export()
        version = self.run_action("backup")["saved"]
        slot = self.slot(self.one)
        slot.unlink()
        new = slot.with_name("new.srm")
        new.write_bytes(b"keep")
        preview = self.run_action("preview", version=version)["preview"]
        self.assertEqual((preview["added"], preview["untouched"]), (1, 1))
        self.run_action("restore", version=version, revision=preview["revision"], confirmed=True)
        self.assertEqual(slot.read_text(), self.one)
        self.assertEqual(new.read_bytes(), b"keep")

    def test_rejects_stale_preview_and_modified_backup(self):
        self.fake_export()
        version = self.run_action("backup")["saved"]
        self.slot(self.one).write_bytes(b"change")
        revision = self.run_action("preview", version=version)["preview"]["revision"]
        self.slot(self.one).write_bytes(b"new")
        with self.assertRaisesRegex(SaveError, "changed"):
            self.run_action("restore", version=version, revision=revision, confirmed=True)
        saved = next((self.root / "player-saves").rglob("test.srm"))
        saved.write_bytes(b"corrupt")
        with self.assertRaisesRegex(SaveError, "corrupt"):
            self.run_action("preview", version=version)
        self.assertEqual(self.slot(self.one).read_bytes(), b"new")

    def test_rejects_links_bad_identifiers_and_other_homes(self):
        self.fake_export()
        with self.assertRaisesRegex(SaveError, "invalid"):
            self.run_action("backup", app=f"{self.two}-{self.game}")
        with self.assertRaisesRegex(SaveError, "invalid"):
            self.run_action("preview", version="../../test")
        slot = self.slot(self.one)
        slot.unlink()
        slot.symlink_to(self.slot(self.two))
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("backup")
        slot.unlink()
        os.link(self.slot(self.two), slot)
        with self.assertRaisesRegex(SaveError, "unsafe_path"):
            self.run_action("backup")

    def test_second_write_failure_rolls_back_first_slot(self):
        self.fake_export()
        slots = [self.slot(self.one), self.slot(self.one).with_name("other.sav")]
        for slot in slots:
            slot.write_bytes(b"first")
        version = self.run_action("backup")["saved"]
        for slot in slots:
            slot.write_bytes(b"second")
        revision = self.run_action("preview", version=version)["preview"]["revision"]
        original = save_files._copy_one
        calls = []

        def write(*args):
            calls.append(args[2])
            if len(calls) == 2:
                raise OSError("test failure")
            original(*args)

        with patch.object(save_files, "_copy_one", write), self.assertRaisesRegex(SaveError, "restore_failed"):
            self.run_action("restore", version=version, revision=revision, confirmed=True)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(slot.read_bytes() == b"second" for slot in slots))

    @unittest.skipUnless(os.environ.get("TEST_LUDUSAVI"), "Set TEST_LUDUSAVI to the pinned bundle")
    def test_real_linux_wine_proton_and_exclusions(self):
        bundle = Path(os.environ["TEST_LUDUSAVI"]).resolve()
        for attr, name in (("BINARY", "ludusavi"), ("MANIFEST", "manifest.yaml")):
            self.enterContext(patch.object(ludusavi, attr, bundle / name))
        shared = self.root / "games"
        shared.mkdir()
        (shared / "game.exe").write_bytes(b"common installation")
        for player in self.one, self.two:
            (self.home(player) / "games").symlink_to(shared)
        for store, path in (
            ("", ".config/StardewValley/Saves"),
            ("gog", ".wine/drive_c/users/retro/AppData/Roaming/StardewValley/Saves"),
            ("steam", ".local/share/Steam/steamapps/compatdata/413150/pfx/drive_c/users/steamuser/AppData/Roaming/StardewValley/Saves"),
        ):
            with self.subTest(store=store):
                self.target = {"title": "Stardew Valley", "store": store}
                if store == "steam":
                    self.target.update(steam_id=413150, title="Example localized title")
                for player in self.one, self.two:
                    directory = self.home(player) / path
                    directory.mkdir(parents=True)
                    (directory / "Farm").write_text(player)
                    (directory / "auth.dat").write_text("private")
                slot = self.home(self.one) / path / "Farm"
                snap = self.run_action("backup")
                self.assertEqual(1, snap["versions"][0]["files"])
                version = snap["saved"]
                slot.write_text("changed")
                preview = self.run_action("preview", version=version)["preview"]
                self.run_action("restore", confirmed=True, version=version, revision=preview["revision"])
                self.assertEqual(slot.read_text(), self.one)
                self.assertEqual((self.home(self.two) / path / "Farm").read_text(), self.two)
                self.assertEqual((self.home(self.one) / path / "auth.dat").read_text(), "private")
                slot.unlink()
        self.target = {"title": "Unknown test title 39884722"}
        with self.assertRaisesRegex(SaveError, "unsupported"):
            self.run_action("backup")
