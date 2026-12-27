#!/usr/bin/env python3
"""Bulk Frame carousel upload, without a TV."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import frame_carousel  # noqa: E402


def write_jpeg(path: Path, width: int = 2160, height: int = 3840) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sof = bytes(
        [
            0xFF, 0xC0, 0x00, 0x11, 0x08,
            (height >> 8) & 0xFF, height & 0xFF,
            (width >> 8) & 0xFF, width & 0xFF,
            0x03, 0x01, 0x11, 0x00, 0x02, 0x11, 0x00, 0x03, 0x11, 0x00,
        ]
    )
    path.write_bytes(b"\xff\xd8" + sof + b"\xff\xd9")


def write_theme(root: Path) -> Path:
    theme = root / "08-Vintage-Travel-and-National-Park-Posters"
    items = []
    for order, title in ((1, "Lassen"), (2, "Yellowstone")):
        stem = f"{order:02d}-{title}"
        write_jpeg(theme / "washi" / f"{stem}-washi.jpg")
        write_jpeg(theme / "sumi" / f"{stem}-sumi.jpg")
        items.append(
            {
                "order": order,
                "group": "",
                "title": title,
                "files": {
                    "washi": f"washi/{stem}-washi.jpg",
                    "sumi": f"sumi/{stem}-sumi.jpg",
                },
            }
        )
    manifest = {
        "schema": "frame-carousel/1",
        "id": "08-vintage-travel-and-national-park-posters",
        "title": "Vintage Travel",
        "display": {
            "orientation": "portrait",
            "width": 2160,
            "height": 3840,
            "format": "jpeg",
            "matte": "none",
            "default_variant": "washi",
            "interval_minutes": 15,
            "shuffle": False,
        },
        "items": items,
    }
    (theme / "carousel.json").write_text(json.dumps(manifest), encoding="utf-8")
    return theme


class FakeArt:
    def __init__(self, tv_ip: str):
        self.tv_ip = tv_ip
        self.uploads = []
        self.deleted = []
        self.selected = None
        self.slideshow = None
        self.connections = 0

    def connect(self):
        self.connections += 1

    def close(self):
        pass

    def upload(self, data: bytes) -> str:
        content_id = f"MY_F{len(self.uploads) + 1}"
        self.uploads.append(content_id)
        return content_id

    def delete_list(self, content_ids):
        self.deleted.extend(content_ids)

    def select_image(self, content_id: str) -> None:
        self.selected = content_id

    def start_slideshow(self, interval_minutes: int, shuffle: bool) -> str:
        self.slideshow = (interval_minutes, shuffle)
        return "set_slideshow_status"


class FrameCarouselTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.theme = write_theme(self.root)
        os.environ["FRAME_CAROUSEL_HOME"] = str(self.root / "state")
        frame_carousel.STATE_DIR = Path(os.environ["FRAME_CAROUSEL_HOME"])
        self.client = FakeArt("127.0.0.1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def upload(self, **kwargs):
        opts = dict(
            tv="127.0.0.1",
            variant="washi",
            group=None,
            all_groups=True,
            extras=False,
            interval=20,
            shuffle=False,
            replace=False,
            dry_run=False,
            wol=None,
            client_factory=lambda _tv: self.client,
            pause=0,
        )
        opts.update(kwargs)
        return frame_carousel.run_upload(self.theme, **opts)

    def test_dry_run_changes_nothing(self) -> None:
        result = self.upload(dry_run=True, tv=None)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(self.client.uploads, [])
        self.assertFalse(frame_carousel.state_path().exists())

    def test_upload_resume_and_slideshow(self) -> None:
        first = self.upload()
        self.assertEqual(first["count"], 2)
        self.assertEqual(self.client.connections, 1)
        self.assertEqual(self.client.slideshow, (20, False))
        self.assertEqual(self.client.selected, "MY_F1")

        second = self.upload()
        self.assertEqual(second["count"], 2)
        self.assertEqual(len(self.client.uploads), 2)

    def test_replace_deletes_previous_ids(self) -> None:
        self.upload()
        self.upload(replace=True)
        self.assertEqual(self.client.deleted, ["MY_F1", "MY_F2"])
        self.assertEqual(len(self.client.uploads), 4)

    def test_switch_uploads_sumi_and_removes_washi(self) -> None:
        self.upload()
        frame_carousel.cmd_switch(
            "08-vintage-travel-and-national-park-posters",
            "sumi",
            "127.0.0.1",
            client_factory=lambda _tv: self.client,
        )
        self.assertEqual(len(self.client.uploads), 4)
        self.assertEqual(self.client.deleted, ["MY_F1", "MY_F2"])
        state = frame_carousel.load_state()
        record = state["carousels"]["08-vintage-travel-and-national-park-posters"]
        self.assertEqual(record["active_variant"], "sumi")
        self.assertNotIn("washi", record["variants"])

    def test_rejects_wrong_size(self) -> None:
        bad = self.theme / "washi" / "01-Lassen-washi.jpg"
        write_jpeg(bad, 100, 100)
        with self.assertRaises(frame_carousel.CarouselError):
            self.upload(dry_run=True, tv=None)


if __name__ == "__main__":
    unittest.main()
