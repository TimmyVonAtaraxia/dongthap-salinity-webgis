import unittest
from hashlib import md5
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, patch

from scripts.collection.fetch_zenodo_rasters_20261129 import download_file, select_files, verify_download


class RasterDownloadTests(unittest.TestCase):
    def setUp(self):
        self.record = {"files": [
            {"key": f"mekong_salinity_12months_waterbody_{y}{suffix}", "size": size,
             "checksum": "md5:37b51d194a7513e45b56f6524f2d51f2", "links": {"self": "https://zenodo.org/file"}}
            for y in (2020, 2021, 2024) for suffix, size in ((".tif", 150_000_000), ("_flags.tif", 10_000), (".metadata.json", 1000))
        ]}

    def test_selects_rasters_and_flags_for_requested_years(self):
        chosen = select_files(self.record, [2020, 2024], 0.6)
        self.assertEqual(len(chosen), 6)
        self.assertTrue(all("2021" not in item["key"] for item in chosen))

    def test_budget_is_checked_before_download(self):
        with self.assertRaisesRegex(ValueError, "budget"):
            select_files(self.record, [2020, 2024], 0.2)

    def test_checksum_mismatch_removes_the_partial_file(self):
        with tempfile.TemporaryDirectory() as folder:
            part = Path(folder) / "sample.part"
            part.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "MD5"):
                verify_download(part, self.record["files"][0]["checksum"])
            self.assertFalse(part.exists())

    def test_retries_a_partial_range_at_the_same_offset(self):
        item = {"key": "sample.tif", "size": 5, "checksum": "md5:" + md5(b"abcde").hexdigest(),
                "links": {"self": "https://zenodo.org/api/records/20003854/files/sample.tif/content"}}
        responses = []
        for bounds, blocks in (("0-2", [b"a"]), ("0-2", [b"abc"]), ("3-4", [b"de"])):
            response = MagicMock(status_code=206, headers={"Content-Range": f"bytes {bounds}/5"})
            response.__enter__.return_value = response
            response.iter_content.return_value = blocks
            responses.append(response)
        with tempfile.TemporaryDirectory() as folder, patch("requests.Session") as mock_session, \
                patch("scripts.collection.fetch_zenodo_rasters_20261129.CHUNK_BYTES", 3):
            get = mock_session.return_value.__enter__.return_value.get
            get.side_effect = responses
            result = download_file(item, Path(folder))
            self.assertEqual(result.read_bytes(), b"abcde")
            self.assertEqual([c.kwargs["headers"]["Range"] for c in get.call_args_list],
                             ["bytes=0-2", "bytes=0-2", "bytes=3-4"])
