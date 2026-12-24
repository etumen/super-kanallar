import unittest
from email.message import Message
from unittest.mock import MagicMock
from urllib.error import HTTPError

from sync_sinemaplus import build_report, check, parse_catalog


class SinemaPlusTests(unittest.TestCase):
    def test_extract_movie_group_and_skip_nonapproved_host(self):
        text = '''#EXTM3U
#EXTINF:-1 tvg-name="A" group-title="TR SİNEMA KANALLARI",A
https://kool.ws/live/play/123
#EXTINF:-1 tvg-name="B" group-title="SPOR KANALLARI",B
https://kool.ws/live/play/124
#EXTINF:-1 tvg-name="C" group-title="SİNEMA KANALLARI",C
https://other.example/test
#EXTINF:-1 tvg-name="D" group-title="SİNEMA KANALLARI",D
https://kool.ws@other.example/test
#EXTINF:-1 tvg-name="A" group-title="SİNEMA KANALLARI",A
https://kool.ws/live/play/123
'''
        self.assertEqual(parse_catalog(text), [("A", "https://kool.ws/live/play/123", "kool.ws")])

    def test_empty_catalog_rejected(self):
        with self.assertRaises(ValueError):
            parse_catalog("#EXTM3U\n")

    def test_http_200_is_not_playback_verification(self):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "application/vnd.apple.mpegurl"
        result = check(("A", "https://kool.ws/live/play/123", "kool.ws"), opener)
        self.assertEqual(result["http_head_status"], "200")
        self.assertFalse(result["playback_verified"])
        self.assertEqual(opener.open.call_args.args[0].get_method(), "HEAD")
        response.read.assert_not_called()

    def test_404_and_405_are_reported_without_get_retry(self):
        for code in (404, 405):
            opener = MagicMock()
            opener.open.side_effect = HTTPError("https://kool.ws/test", code, "error", {}, None)
            result = check(("A", "https://kool.ws/test", "kool.ws"), opener)
            self.assertEqual(result["http_head_status"], str(code))
            self.assertEqual(opener.open.call_count, 1)

    def test_report_does_not_publish_stream_addresses(self):
        rows = [("A", "https://kool.ws/private-test", "kool.ws")]
        report = build_report(rows, lambda r: {"name": r[0], "source_host": r[2],
                              "http_head_status": "404", "content_type": "",
                              "playback_verified": False})
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["http_status_counts"], {"404": 1})
        self.assertNotIn("private-test", str(report))


if __name__ == "__main__":
    unittest.main()
