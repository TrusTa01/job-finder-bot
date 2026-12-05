"""Telegram channels: removing one (also one listed in config.yaml), bringing it back, and discovery not re-adding it.
Needs config.yaml because jobbot.tgchannels reads it, so it is skipped without one."""
import sqlite3
import unittest
from pathlib import Path

HAS_CONFIG = (Path(__file__).resolve().parent.parent / "config.yaml").exists()


@unittest.skipUnless(HAS_CONFIG, "needs config.yaml")
class ChannelTests(unittest.TestCase):
    def setUp(self):
        from jobbot import tgchannels
        self.tg = tgchannels
        self._config = tgchannels.CHANNELS
        tgchannels.CHANNELS = ("from_config",)
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row  # as store.connect() does
        self.db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")

    def tearDown(self):
        self.tg.CHANNELS = self._config

    def test_lists_config_and_chat_channels(self):
        self.tg.remember_channel(self.db, "added_in_chat")
        self.assertEqual(self.tg.channels(self.db), ("from_config", "added_in_chat"))

    def test_a_config_channel_can_be_removed(self):
        self.tg.forget_channel(self.db, "from_config")
        self.assertEqual(self.tg.channels(self.db), ())

    def test_removal_is_case_insensitive_and_keeps_the_others(self):
        self.tg.remember_channel(self.db, "Other_Channel")
        self.tg.forget_channel(self.db, "other_channel")
        self.assertEqual(self.tg.channels(self.db), ("from_config",))

    def test_a_removed_channel_is_not_brought_back_by_discovery(self):
        self.tg.forget_channel(self.db, "found_one")
        self.tg.remember_channel(self.db, "found_one")
        self.assertNotIn("found_one", self.tg.channels(self.db))

    def test_add_channel_brings_a_removed_one_back_without_a_network_check(self):
        for name in ("from_config", "added_in_chat"):
            self.tg.remember_channel(self.db, name) if name != "from_config" else None
        self.tg.forget_channel(self.db, "from_config")
        self.tg.forget_channel(self.db, "added_in_chat")
        self.assertEqual(self.tg.channels(self.db), ())
        self.assertIn("возвращён", self.tg.add_channel(self.db, "from_config"))
        self.assertIn("возвращён", self.tg.add_channel(self.db, "@added_in_chat"))
        self.assertEqual(sorted(self.tg.channels(self.db)), ["added_in_chat", "from_config"])


if __name__ == "__main__":
    unittest.main()
