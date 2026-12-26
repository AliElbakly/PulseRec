import io
import math
import re
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import aiohttp
from aiohttp.test_utils import AioHTTPTestCase

from devices import list_audio_devices, list_monitors, list_windows
from encoders import probe_available_encoders
from main import SESSION_TOKEN_KEY, create_app
from recorder import RecorderManager


def _make_sample_wav(seconds: float = 0.6, sr: int = 48000) -> bytes:
    n = int(seconds * sr)
    pcm = bytearray()
    for i in range(n):
        val = int(8000 * math.sin(2 * math.pi * 440 * i / sr))
        pcm += struct.pack("<hh", val, val)
    data_size = len(pcm)
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_size, b"WAVE",
        b"fmt ", 16, 1, 2, sr, sr * 4, 4, 16,
        b"data", data_size,
    )
    return hdr + bytes(pcm)


class PulseRecSmokeAndSecurityTests(AioHTTPTestCase):
    async def get_application(self):
        self.manager = RecorderManager()
        self.app_inst = create_app(self.manager)
        self.token = self.app_inst[SESSION_TOKEN_KEY]
        return self.app_inst

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.manager.shutdown()

    async def test_offline_headers_and_token_injection(self):
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))
        self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        body = await resp.text()
        m = re.search(r'<meta name="pulserec-token" content="([^"]+)"', body)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), self.token)

    async def test_csrf_and_origin_protection(self):
        # 1. Missing token -> 403
        r1 = await self.client.post("/api/settings", json={"fps": 30})
        self.assertEqual(r1.status, 403)

        # 2. Cross-origin with valid token -> 403
        r2 = await self.client.post(
            "/api/settings",
            json={"fps": 30},
            headers={"X-PulseRec-Token": self.token, "Origin": "https://evil.example"},
        )
        self.assertEqual(r2.status, 403)

        # 3. Valid token + local origin -> 200
        r3 = await self.client.post(
            "/api/settings",
            json={"fps": self.manager.settings.get("fps", 30)},
            headers={"X-PulseRec-Token": self.token},
        )
        self.assertEqual(r3.status, 200)

    async def test_path_traversal_blocked(self):
        r = await self.client.delete(
            "/api/recordings/..%5Cmain.py",
            headers={"X-PulseRec-Token": self.token},
        )
        self.assertEqual(r.status, 404)

    async def test_bootstrap_includes_monitors_windows_and_encoders(self):
        r = await self.client.get("/api/bootstrap")
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertGreaterEqual(len(data["monitors"]), 1)
        self.assertIsInstance(data["windows"], list)
        self.assertGreaterEqual(len(data["status"]["availableEncoders"]), 1)

    async def test_upload_enhance_deepfilter_roundtrip(self):
        wav_bytes = _make_sample_wav(0.5)
        form = aiohttp.FormData()
        form.add_field("strength", "medium")
        form.add_field("file", io.BytesIO(wav_bytes), filename="smoke_test_voice.wav", content_type="audio/wav")

        r = await self.client.post(
            "/api/recordings/upload-enhance",
            data=form,
            headers={"X-PulseRec-Token": self.token},
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertTrue(data.get("ok"))
        created_name = data["created"]["name"]
        self.assertIn("_enhanced", created_name)

        # Clean up test output
        r_del = await self.client.delete(
            f"/api/recordings/{created_name}",
            headers={"X-PulseRec-Token": self.token},
        )
        self.assertEqual(r_del.status, 200)

    async def test_compact_bar_route_and_timer_overlay_settings(self):
        r = await self.client.get("/bar")
        self.assertEqual(r.status, 200)
        self.assertIn("default-src 'self'", r.headers.get("Content-Security-Policy", ""))
        body = await r.text()
        self.assertIn(f'content="{self.token}"', body)

        orig = dict(self.manager.settings)
        try:
            r_set = await self.client.post(
                "/api/settings",
                json={
                    "captureMode": "area",
                    "areaRect": {"x": 100, "y": 100, "width": 801, "height": 601},
                    "resolution": "720",
                    "countdownSec": 5,
                    "autoStopSec": 620,
                    "highlightClick": True,
                    "highlightCursor": True,
                    "showKeys": True,
                },
                headers={"X-PulseRec-Token": self.token},
            )
            self.assertEqual(r_set.status, 200)
            s = (await r_set.json())["settings"]
            self.assertEqual(s["areaRect"]["width"], 800)  # clamped to even
            self.assertEqual(s["areaRect"]["height"], 600)
            self.assertEqual(s["resolution"], "720")
            self.assertEqual(s["countdownSec"], 5)
            self.assertEqual(s["autoStopSec"], 620)
            self.assertTrue(s["highlightClick"])

            # Verify 540p resolution also accepted
            r_540 = await self.client.post(
                "/api/settings",
                json={"resolution": "540"},
                headers={"X-PulseRec-Token": self.token},
            )
            self.assertEqual(r_540.status, 200)
            self.assertEqual((await r_540.json())["settings"]["resolution"], "540")
        finally:
            self.manager.update_settings(orig)


class HardwareDiscoveryTests(unittest.TestCase):
    def test_devices_and_encoders(self):
        self.assertGreaterEqual(len(list_monitors()), 1)
        self.assertIsInstance(list_windows(), list)
        aud = list_audio_devices()
        self.assertIn("render", aud)
        self.assertIn("capture", aud)
        encs = probe_available_encoders()
        self.assertGreaterEqual(len(encs), 1)


if __name__ == "__main__":
    unittest.main()
