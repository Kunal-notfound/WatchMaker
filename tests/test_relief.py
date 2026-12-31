"""Reference-image relief meshes, embedded PNG textures and glTF export."""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from watchcad import mesh as M, relief


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def _png(width: int, height: int, rgba: list[tuple[int, int, int, int]],
         *, color_type: int = 6) -> bytes:
    raw = bytearray()
    for row in range(height):
        raw.append(0)
        for column in range(width):
            red, green, blue, alpha = rgba[row * width + column]
            if color_type == 6:
                raw += bytes((red, green, blue, alpha))
            elif color_type == 2:
                raw += bytes((red, green, blue))
            elif color_type == 0:
                raw.append(red)
        # filter type 0 (None) for every scanline
    channels = {0: 1, 2: 3, 6: 4}[color_type]
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(bytes(raw)))
            + _chunk(b"IEND", b""))


def _disc_png(size: int = 32) -> bytes:
    pixels = []
    for y in range(size):
        for x in range(size):
            dx = x - (size - 1) / 2.0
            dy = y - (size - 1) / 2.0
            inside = math.hypot(dx, dy) <= size * 0.34
            shade = 80 + int(140 * (x / max(1, size - 1)))
            pixels.append((shade, 120, 160, 255) if inside else (0, 0, 0, 0))
    return _png(size, size, pixels)


def _glb_json(blob: bytes) -> dict:
    magic, version, total = struct.unpack("<III", blob[:12])
    length, kind = struct.unpack("<II", blob[12:20])
    return json.loads(blob[20:20 + length].decode("utf-8"))


class ReliefMeshTests(unittest.TestCase):
    def test_png_decoder_handles_rgba_rgb_and_gray(self):
        blob = _disc_png(12)
        width, height, rgba = relief.decode_png_rgba(blob)
        self.assertEqual((width, height), (12, 12))
        self.assertEqual(len(rgba), 12 * 12 * 4)
        rgb = _png(2, 2, [(255, 0, 0, 255)] * 4, color_type=2)
        _, _, decoded = relief.decode_png_rgba(rgb)
        self.assertEqual(decoded[:4], bytes((255, 0, 0, 255)))
        gray = _png(2, 1, [(64, 64, 64, 255), (200, 200, 200, 255)],
                    color_type=0)
        _, _, decoded = relief.decode_png_rgba(gray)
        self.assertEqual(decoded, bytes((64, 64, 64, 255, 200, 200, 200, 255)))

    def test_rejects_bad_inputs_and_empty_mask(self):
        with self.assertRaises(relief.ReliefError):
            relief.decode_png_rgba(b"not a png")
        with self.assertRaises(relief.ReliefError):
            relief.relief_mesh(b"not a png", name="bad", width_mm=4, height_mm=4)
        transparent = _png(4, 4, [(0, 0, 0, 0)] * 16)
        with self.assertRaises(relief.ReliefError):
            relief.relief_mesh(transparent, name="empty", width_mm=4,
                               height_mm=4, grid=4)
        blob = _disc_png(8)
        with self.assertRaises(relief.ReliefError):
            relief.relief_mesh(blob, name="bad", width_mm=0, height_mm=4)
        with self.assertRaises(relief.ReliefError):
            relief.relief_mesh(blob, name="bad", width_mm=4, height_mm=4,
                               mode="ADD")
        with self.assertRaises(relief.ReliefError):
            relief.relief_mesh(blob, name="clipped", width_mm=4, height_mm=4,
                               clip_disc=(50.0, 50.0, 1.0), grid=4)

    def test_alpha_mask_builds_closed_solid_with_uvs_and_texture(self):
        blob = _disc_png(32)
        mesh = relief.relief_mesh(
            blob, name="relief_test", width_mm=10.0, height_mm=10.0,
            z=2.0, thickness_mm=0.2, depth_mm=0.4, grid=12,
            color="#204436", alpha_cutoff=0.4)
        self.assertEqual(M.validate_mesh(mesh), [])
        self.assertEqual(mesh.texture["png"], blob)
        self.assertEqual(mesh.texture["mode"], "MASK")
        self.assertAlmostEqual(mesh.texture["alpha_cutoff"], 0.4)
        self.assertEqual(mesh.meta["provenance_tag"], "visual_only")
        self.assertFalse(mesh.meta["material_claim"])
        self.assertEqual(mesh.meta["relief"]["footprint"], "alpha_mask")
        self.assertGreater(mesh.meta["relief"]["filled_cells"], 0)
        self.assertLess(mesh.meta["relief"]["filled_cells"], 12 * 12)
        self.assertEqual(mesh.meta["relief"]["alpha_mode"], "MASK")
        self.assertIsNotNone(mesh.uvs)
        self.assertEqual(len(mesh.uvs), len(mesh.verts))
        for u, v in mesh.uvs:
            self.assertGreaterEqual(u, 0.0)
            self.assertLessEqual(u, 1.0)
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)
        bounds = mesh.bounds()
        # The circular cutout removes the corners of the square grid.
        self.assertLess(bounds["size"][0], 9.99)
        self.assertLess(bounds["size"][1], 9.99)
        self.assertGreaterEqual(bounds["min"][2], 2.0)
        self.assertGreater(bounds["max"][2], 2.2)

        split = M.split_creases(mesh)
        self.assertEqual(M.validate_mesh(split), [])
        self.assertEqual(len(split.uvs), len(split.verts))
        original_uvs = set(mesh.uvs)
        self.assertTrue(all(pair in original_uvs for pair in split.uvs))
        self.assertEqual(split.texture["png"], blob)

    def test_clip_disc_stays_inside_radius(self):
        pixels = [(200, 180, 150, 255)] * 64
        opaque = _png(8, 8, pixels)
        full = relief.relief_mesh(opaque, name="full", width_mm=10.0,
                                  height_mm=10.0, grid=8)
        self.assertEqual(M.validate_mesh(full), [])
        clipped = relief.relief_mesh(
            opaque, name="clipped", width_mm=10.0, height_mm=10.0, grid=8,
            clip_disc=(0.0, 0.0, 3.5))
        self.assertEqual(M.validate_mesh(clipped), [])
        for x, y, _ in clipped.verts:
            self.assertLessEqual(math.hypot(x, y), 3.5 + 1e-6)

    def test_gltf_embeds_png_texture_without_changing_plain_meshes(self):
        blob = _disc_png(24)
        mesh = relief.relief_mesh(
            blob, name="relief_export", width_mm=8.0, height_mm=8.0,
            z=1.0, grid=10, color="#204436", alpha_cutoff=0.35)
        document = M.to_gltf([mesh], "relief", {"revision": 3})
        self.assertEqual(len(document["images"]), 1)
        self.assertEqual(len(document["textures"]), 1)
        self.assertEqual(document["samplers"][0]["wrapS"], 33071)
        image = document["images"][0]
        self.assertEqual(image["mimeType"], "image/png")
        self.assertIn("bufferView", image)
        self.assertNotIn("uri", image)
        material = document["materials"][0]
        pbr = material["pbrMetallicRoughness"]
        self.assertEqual(pbr["baseColorTexture"], {"index": 0, "texCoord": 0})
        self.assertEqual(material["alphaMode"], "MASK")
        self.assertAlmostEqual(material["alphaCutoff"], 0.35)
        self.assertEqual(material["extras"]["texture_png"], True)
        self.assertEqual(material["extras"]["texture_mode"], "MASK")
        self.assertEqual(material["extras"]["alpha_cutoff"], 0.35)
        self.assertEqual(material["extras"]["texture_sha256"],
                         mesh.texture["sha256"])
        # The part colour survives as baseColorFactor so live dial recolours
        # can tint the embedded reference map.
        self.assertLess(pbr["baseColorFactor"][1], 0.5)

        # A mesh with no embedded map keeps the original minimal document.
        plain = M.box(0, 0, 0, 1, 1, 1)
        plain_doc = M.to_gltf([plain], "plain")
        for key in ("images", "textures", "samplers"):
            self.assertNotIn(key, plain_doc)

    def test_glb_is_deterministic_and_contains_png_bytes(self):
        blob = _disc_png(20)
        mesh = relief.relief_mesh(blob, name="relief_glb", width_mm=6.0,
                                  height_mm=6.0, grid=8)
        first = M.to_glb([mesh], "relief", {"revision": 1})
        second = M.to_glb([mesh], "relief", {"revision": 1})
        self.assertEqual(first, second)
        self.assertIn(blob, first)
        document = _glb_json(first)
        image = document["images"][0]
        view = document["bufferViews"][image["bufferView"]]
        self.assertEqual(view["byteLength"], len(blob))
        self.assertNotIn("target", view)
        self.assertIn("baseColorTexture",
                      document["materials"][0]["pbrMetallicRoughness"])


class ReliefManifestTests(unittest.TestCase):
    def test_sprite_clip_radius_scales_with_the_dial(self):
        blob = _png(4, 4, [(200, 180, 150, 255)] * 16)
        manifest = {
            "pixel_map": {
                "center_px": [50, 50],
                "pixels_per_mm": 10.0,
                "display_dial_radius_mm": 20.0,
            },
            "sprites": {
                "square": {
                    "file": "square.png",
                    "crop_px": [0, 0, 100, 100],
                },
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "square.png").write_bytes(blob)
            mesh = relief.reference_sprite_mesh(
                manifest, "square", base_dir=folder, scale=3.0, grid=4)
        # Scaled 10 mm crop becomes 30 mm; all four corner cells survive
        # because the clip disc scales with the sprite (radius 59.46 mm).
        box = mesh.bounds()
        self.assertAlmostEqual(box["size"][0], 30.0, places=3)
        self.assertAlmostEqual(box["size"][1], 30.0, places=3)

    def test_manifest_dial_radius_rejects_invalid_override(self):
        self.assertEqual(relief.manifest_dial_radius({}), 18.9952)
        self.assertEqual(relief.manifest_dial_radius(
            {"pixel_map": {"display_dial_radius_mm": "bad"}}, 12.0), 12.0)
        self.assertEqual(relief.manifest_dial_radius(
            {"pixel_map": {"display_dial_radius_mm": -4}}, 12.0), 12.0)
        self.assertEqual(relief.manifest_dial_radius(
            {"pixel_map": {"display_dial_radius_mm": 20.0}}), 20.0)


if __name__ == "__main__":
    unittest.main()
