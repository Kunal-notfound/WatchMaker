"""Reference media ingestion: images, video frames, PDF text and isolation."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

from watchcad import calibration, media_ingest
from watchcad.store import ConversationStore


def image_bytes(size: tuple[int, int] = (80, 60),
                color: tuple[int, int, int] = (24, 48, 72)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


def make_video(path: Path) -> bytes:
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=1",
        "-c:v", "mpeg4", "-q:v", "5", str(path),
    ]
    subprocess.run(command, check=True, timeout=30,
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE)
    return path.read_bytes()


def make_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 14 Tf 30 100 Td ({escaped}) Tj ET".encode("utf-8")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
         b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
         + stream + b"\nendstream"),
    ]
    document = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, item in enumerate(objects, 1):
        offsets.append(len(document))
        document += f"{index} 0 obj\n".encode("ascii") + item + b"\nendobj\n"
    xref = len(document)
    document += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    document += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        document += f"{offset:010d} 00000 n \n".encode("ascii")
    document += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n").encode("ascii")
    return bytes(document)


class MediaIngestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        from watchcad import api
        cls.api = api
        cls.old_store = api.STORE
        cls.store = ConversationStore(str(Path(cls.tmp.name) / "media.sqlite3"))
        api.STORE = cls.store
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.store.close()
        cls.api.STORE = cls.old_store
        cls.tmp.cleanup()

    def setUp(self):
        self.session = "media-" + self._testMethodName

    def request(self, path: str, body: dict | None = None, *,
                session: str | None = None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json",
                     "X-WatchCAD-Session": session or self.session},
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            finally:
                exc.close()

    def request_bytes(self, path: str, *, session: str | None = None):
        request = urllib.request.Request(
            self.base + path,
            headers={"X-WatchCAD-Session": session or self.session})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read()
            finally:
                exc.close()

    def data_url(self, blob: bytes, mime: str) -> str:
        return calibration.encode_data_url(blob, mime)

    def test_image_ingest_preserves_bytes_and_returns_bounded_provenance(self):
        status, before = self.request("/api/state")
        self.assertEqual(status, 200, before)
        blob = image_bytes()
        status, payload = self.request("/api/media/ingest", {
            "filename": "dial.png",
            "data_url": self.data_url(blob, "image/png"),
            "kind": "image",
        })
        self.assertEqual(status, 200, payload)
        provenance = payload["provenance"]
        self.assertEqual(provenance["media_kind"], "image")
        self.assertTrue(provenance["image_extracted"])
        self.assertEqual(provenance["image_extraction_status"], "original_image")
        self.assertEqual(provenance["metadata"]["width"], 80)
        self.assertEqual(provenance["metadata"]["height"], 60)
        self.assertTrue(provenance["can_mutate_spec"] is False)
        self.assertGreater(provenance["confidence_cap"], 0.0)
        self.assertLessEqual(provenance["confidence_cap"], 0.85)
        self.assertEqual(payload["asset"]["size_bytes"], len(blob))
        self.assertTrue(payload["thumbnail"]["asset_id"])

        status, stored = self.request_bytes(
            f"/api/re/asset-bytes?id={payload['asset']['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(stored, blob)
        status, stored = self.request_bytes(
            f"/api/references/asset?id={payload['reference']['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(stored, blob)

        status, project = self.request("/api/re/project")
        self.assertEqual(status, 200, project)
        self.assertIn(provenance["id"],
                      [row["id"] for row in project["media_ingests"]])

        status, after = self.request("/api/state")
        self.assertEqual(status, 200, after)
        self.assertEqual(before["revision"], after["revision"])
        self.assertEqual(before["spec"]["data"]["derived"]["checksum"],
                         after["spec"]["data"]["derived"]["checksum"])

    def test_video_extraction_is_bounded_even_and_deterministic(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg and ffprobe are required")
        with tempfile.TemporaryDirectory() as directory:
            blob = make_video(Path(directory) / "clip.mp4")
        url = self.data_url(blob, "video/mp4")
        status, payload = self.request("/api/media/ingest", {
            "filename": "clip.mp4",
            "data_url": url,
            "kind": "video",
            "max_frames": 4,
        })
        self.assertEqual(status, 200, payload)
        provenance = payload["provenance"]
        self.assertEqual(provenance["media_kind"], "video")
        self.assertTrue(provenance["image_extracted"])
        self.assertEqual(provenance["image_extraction_status"], "extracted")
        self.assertGreaterEqual(provenance["frame_count"], 1)
        self.assertLessEqual(provenance["frame_count"], 4)
        frames = provenance["frames"]
        self.assertEqual(len(frames), provenance["frame_count"])
        timestamps = [row["timestamp_s"] for row in frames]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertGreater(provenance["metadata"]["duration_s"], 0)
        for frame in frames:
            self.assertTrue(frame["frame_id"].startswith("frame_"))
            self.assertTrue(frame["asset_id"])
            self.assertTrue(frame["reference_id"])
            self.assertLessEqual(frame["width"], media_ingest.FRAME_MAX_WIDTH)
            self.assertLessEqual(frame["height"], media_ingest.FRAME_MAX_HEIGHT)

        status, frame_bytes = self.request_bytes(
            f"/api/re/asset-bytes?id={frames[0]['asset_id']}")
        self.assertEqual(status, 200)
        self.assertTrue(frame_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        first = media_ingest.ingest_media(
            "clip.mp4", url, "video", max_frames=4)
        second = media_ingest.ingest_media(
            "clip.mp4", url, "video", max_frames=4)
        self.assertEqual([row["frame_id"] for row in first["frames"]],
                         [row["frame_id"] for row in second["frames"]])
        self.assertEqual([row["timestamp_s"] for row in first["frames"]],
                         [row["timestamp_s"] for row in second["frames"]])

    def test_size_mime_extension_and_content_are_rejected(self):
        blob = image_bytes()
        status, payload = self.request("/api/media/ingest", {
            "filename": "too-big.png",
            "data_url": self.data_url(
                b"\0" * (media_ingest.DEFAULT_MAX_BYTES + 1), "image/png"),
            "kind": "image",
        })
        self.assertEqual(status, 400, payload)
        self.assertIn("exceeds", payload["error"])

        status, payload = self.request("/api/media/ingest", {
            "filename": "note.txt",
            "data_url": self.data_url(blob, "image/png"),
            "kind": "image",
        })
        self.assertEqual(status, 400, payload)

        status, payload = self.request("/api/media/ingest", {
            "filename": "clip.mp4",
            "data_url": self.data_url(blob, "image/png"),
            "kind": "video",
        })
        self.assertEqual(status, 400, payload)

        status, payload = self.request("/api/media/ingest", {
            "filename": "fake.png",
            "data_url": self.data_url(b"not a real image", "image/png"),
            "kind": "image",
        })
        self.assertEqual(status, 400, payload)
        self.assertIn("image", payload["error"].lower())

        status, payload = self.request("/api/media/ingest", {
            "filename": "archive.zip",
            "data_url": self.data_url(b"PK\x03\x04", "application/zip"),
            "kind": "",
        })
        self.assertEqual(status, 400, payload)

    def test_pdf_text_is_extracted_or_honestly_unavailable(self):
        blob = make_pdf("case diameter 39 mm")
        url = self.data_url(blob, "application/pdf")
        status, payload = self.request("/api/media/ingest", {
            "filename": "sheet.pdf",
            "data_url": url,
            "kind": "pdf",
        })
        self.assertEqual(status, 200, payload)
        provenance = payload["provenance"]
        self.assertEqual(provenance["media_kind"], "pdf")
        self.assertFalse(provenance["image_extracted"])
        self.assertEqual(provenance["image_extraction_status"], "not_applicable")
        self.assertEqual(provenance["confidence_cap"], 0.6)
        if shutil.which("pdftotext"):
            self.assertEqual(provenance["text"]["status"], "extracted")
            self.assertIn("39 mm", provenance["text"]["text"])
        else:
            self.assertEqual(provenance["text"]["status"], "unavailable")
            self.assertEqual(provenance["text"]["text"], "")
        status, stored = self.request_bytes(
            f"/api/re/asset-bytes?id={payload['asset']['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(stored, blob)

        with mock.patch("watchcad.media_ingest.shutil.which",
                        return_value=None):
            result = media_ingest.ingest_media("sheet.pdf", url, "pdf")
        self.assertFalse(result["image_extracted"])
        self.assertEqual(result["text"]["status"], "unavailable")
        self.assertEqual(result["text"]["text"], "")
        self.assertEqual(result["metadata"]["page_count"], None)

    def test_media_evidence_is_session_bound(self):
        blob = image_bytes()
        status, payload = self.request("/api/media/ingest", {
            "filename": "session-a.png",
            "data_url": self.data_url(blob, "image/png"),
            "kind": "image",
        })
        self.assertEqual(status, 200, payload)
        asset_id = payload["asset"]["id"]
        reference_id = payload["reference"]["id"]

        other = self.session + "-other"
        status, listing = self.request("/api/re/assets", session=other)
        self.assertEqual(status, 200, listing)
        self.assertNotIn(asset_id, [row["id"] for row in listing["assets"]])

        status, _ = self.request_bytes(
            f"/api/re/asset-bytes?id={asset_id}", session=other)
        self.assertEqual(status, 404)
        status, _ = self.request_bytes(
            f"/api/references/asset?id={reference_id}", session=other)
        self.assertEqual(status, 404)

        status, project = self.request("/api/re/project", session=other)
        self.assertEqual(status, 200, project)
        self.assertEqual(project["media_ingests"], [])


if __name__ == "__main__":
    unittest.main()
