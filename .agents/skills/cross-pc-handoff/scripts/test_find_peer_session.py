"""Tests for find_peer_session.py pure logic. No ssh; the remote script is only checked, not run."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("find_peer_session", Path(__file__).with_name("find_peer_session.py"))
assert _spec is not None and _spec.loader is not None
fps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fps)

REC = {"host": "PEER", "pid": 21512, "sessionId": "0a1b2c3d-1111-4222-8333-444455556666",
       "cwd": "X:\\src\\widget", "status": "idle", "name": "widget-81",
       "kind": "interactive", "startedAt": 1797105219482, "alive": True}


class Parse(unittest.TestCase):
    def test_array_with_bom_and_noise(self):
        text = "\ufeffsome banner\n" + '[{"sessionId":"a"},{"sessionId":"b"}]'
        self.assertEqual([r["sessionId"] for r in fps.parse_records(text)], ["a", "b"])

    def test_single_object_and_empty(self):
        self.assertEqual(fps.parse_records('{"sessionId":"a"}'), [{"sessionId": "a"}])
        self.assertEqual(fps.parse_records(""), [])


class Match(unittest.TestCase):
    def test_id_and_prefix(self):
        self.assertTrue(fps.matches(REC, "0a1b2c3d-1111-4222-8333-444455556666"))
        self.assertTrue(fps.matches(REC, "0A1B2C"))
        self.assertFalse(fps.matches(REC, "0a1b2"))  # too short to be a prefix
        self.assertFalse(fps.matches(REC, "deadbeef"))

    def test_name_and_project(self):
        self.assertTrue(fps.matches(REC, "widget-81"))
        self.assertTrue(fps.matches(REC, "widget"))
        self.assertTrue(fps.matches(REC, "get-81"))
        self.assertFalse(fps.matches(REC, "vault"))

    def test_no_query_matches_everything(self):
        self.assertTrue(fps.matches(REC, None))


class Main(unittest.TestCase):
    def test_filters_dead_sessions_and_reports_errors(self):
        dead = dict(REC, sessionId="aaaaaaaa-0000", alive=False)
        with mock.patch.object(fps, "query_peer", side_effect=[([REC, dead], None), ([], "other: ssh exited 255")]), \
                mock.patch("builtins.print") as out:
            code = fps.main(["--peer", "zz", "--peer", "other", "--json"])
        self.assertEqual(code, 0)
        printed = out.call_args_list[0].args[0]
        self.assertIn("0a1b2c3d", printed)
        self.assertNotIn("aaaaaaaa-0000", printed)

    def test_exit_codes(self):
        with mock.patch.object(fps, "query_peer", return_value=([], None)), mock.patch("builtins.print"):
            self.assertEqual(fps.main(["--peer", "zz", "--match", "0a1b2c3d"]), 1)
        with mock.patch.object(fps, "query_peer", return_value=([], "zz: ssh exited 255")), mock.patch("builtins.print"):
            self.assertEqual(fps.main(["--peer", "zz"]), 2)

    def test_rejects_non_alias(self):
        self.assertEqual(fps.query_peer("a b; rm")[0], [])

    def test_remote_script_is_read_only(self):
        for verb in ("Set-Content", "Remove-Item", "Out-File", "New-Item", "Stop-Process", "Move-Item"):
            self.assertNotIn(verb, fps.REMOTE)


if __name__ == "__main__":
    unittest.main()
