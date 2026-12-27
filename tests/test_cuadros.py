#!/usr/bin/env python3
"""Bulk Cuadros import fills metadata and can become a carousel."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cuadros  # noqa: E402
from test_frame_carousel import write_theme  # noqa: E402


class CuadrosImportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.theme = write_theme(self.root)
        cuadros.CUADROS_FILE = str(self.root / "cuadros.json")
        self.uploads = self.root / "uploads"
        self.thumbs = self.root / "thumbs"
        self.uploads.mkdir()
        self.thumbs.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_import_fills_title_author_style_and_series(self) -> None:
        manifest = json.loads((self.theme / "carousel.json").read_text(encoding="utf-8"))
        manifest["items"][0]["artist"] = "Works Progress Administration"
        manifest["items"][1]["artist"] = "Works Progress Administration"
        manifest["items"][1]["group"] = "Parques"
        (self.theme / "carousel.json").write_text(json.dumps(manifest), encoding="utf-8")

        result = cuadros.import_theme(
            self.theme,
            variant="washi",
            upload_folder=str(self.uploads),
            thumbnail_folder=str(self.thumbs),
            make_thumbnail=lambda _path: b"thumb",
        )
        self.assertEqual(result["count"], 2)
        first, second = result["artworks"]
        self.assertEqual(first["titulo"], "Lassen")
        self.assertEqual(first["autor"], "Works Progress Administration")
        self.assertEqual(first["serie"], "Vintage Travel")
        self.assertEqual(first["estilo"], "Vintage Travel")
        self.assertEqual(second["estilo"], "Parques")
        self.assertEqual(second["serie"], "Vintage Travel")

        carousel = cuadros.convert_collection(result["collection_id"])
        self.assertEqual(carousel["name"], "Vintage Travel")
        self.assertEqual([item["titulo"] for item in carousel["items"]], ["Lassen", "Yellowstone"])
        self.assertEqual(carousel["items"][0]["autor"], "Works Progress Administration")


if __name__ == "__main__":
    unittest.main()
