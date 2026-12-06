"""When a running /rebuild stops: a newer /rebuild (start time in rebuild.replace) or the cancel button of its own message."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import rebuild_drafts as rb


class StopTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        patches = [mock.patch.object(rb, "CANCEL", d / "rebuild.cancel"), mock.patch.object(rb, "REPLACE", d / "rebuild.replace"),
                   mock.patch.dict(rb._RUN, {"msg": "100", "started": 1000, "ran": True})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def test_runs_when_no_flags(self):
        self.assertFalse(rb._cancelled())

    def test_newer_rebuild_stops_older_run(self):
        rb.REPLACE.write_text("1005")
        self.assertTrue(rb._replaced())
        self.assertTrue(rb._cancelled())

    def test_own_start_time_does_not_stop_the_newest_run(self):
        rb.REPLACE.write_text("1000")
        self.assertFalse(rb._cancelled())

    def test_run_by_hand_is_never_replaced(self):
        rb._RUN["started"] = 0
        rb.REPLACE.write_text("1005")
        self.assertFalse(rb._cancelled())

    def test_cancel_button_stops_only_its_own_run(self):
        rb.CANCEL.write_text("100")
        self.assertTrue(rb._cancelled())
        rb.CANCEL.write_text("200")
        self.assertFalse(rb._cancelled())
        rb.CANCEL.write_text("1")  # the flag of older code: means nothing now
        self.assertFalse(rb._cancelled())


if __name__ == "__main__":
    unittest.main()
