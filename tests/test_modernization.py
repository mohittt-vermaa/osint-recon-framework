from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from core.engine import ProbeResult, ReconEngine
from core.utils import chunk_text, load_json, save_json, sha1_hex
from interfaces.cli import build_parser
from modules import breach_checker, metadata_extractor, username_recon


class FakeEngine:
    def __init__(self, result: ProbeResult) -> None:
        self.result = result
        self.urls: list[str] = []

    async def fetch(self, url: str, **_: Any) -> ProbeResult:
        self.urls.append(url)
        return self.result


class UtilityTests(unittest.TestCase):
    def test_chunk_text_validates_size(self) -> None:
        self.assertEqual(chunk_text("abcdef", 2), ["ab", "cd", "ef"])
        with self.assertRaises(ValueError):
            chunk_text("abc", 0)

    def test_save_and_load_json_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "report.json"
            save_json(path, {"ok": True})
            self.assertEqual(load_json(path), {"ok": True})
            self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))


class EngineAndCliValidationTests(unittest.TestCase):
    def test_engine_rejects_unsafe_or_invalid_settings(self) -> None:
        with self.assertRaises(ValueError):
            ReconEngine(max_concurrency=0)
        with self.assertRaises(ValueError):
            ReconEngine(total_timeout=1, connect_timeout=2)
        with self.assertRaises(ValueError):
            ReconEngine(retries=-1)

    def test_cli_bounds_concurrency_and_retries(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--concurrency", "0", "username", "octocat"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--retries", "99", "username", "octocat"])


class UsernameReconTests(unittest.IsolatedAsyncioTestCase):
    def test_load_platforms_validates_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "platforms.json"
            path.write_text(json.dumps({"platforms": [{"name": "Example"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                username_recon.load_platforms(path)

    async def test_probe_url_encodes_username(self) -> None:
        engine = FakeEngine(ProbeResult(url="", status=200, body="hello"))
        platform = {
            "name": "Example",
            "category": "test",
            "url": "https://example.com/{username}",
            "match": {"found_status": [200]},
        }

        result = await username_recon.probe_platform(engine, platform, "a/b c")  # type: ignore[arg-type]

        self.assertEqual(engine.urls, ["https://example.com/a%2Fb%20c"])
        self.assertEqual(result.state, username_recon.FOUND)


class MetadataTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_non_http_url_without_fetching(self) -> None:
        engine = FakeEngine(ProbeResult(url="", status=200))
        report = await metadata_extractor.extract(engine, "file:///etc/passwd")  # type: ignore[arg-type]
        self.assertFalse(report["found"])
        self.assertEqual(engine.urls, [])

    async def test_resolves_relative_canonical_url(self) -> None:
        body = """
        <html><head>
          <title>Example</title>
          <meta property="og:title" content="Example OG">
          <link rel="canonical" href="/profile">
        </head></html>
        """
        engine = FakeEngine(ProbeResult(url="", status=200, body=body))
        report = await metadata_extractor.extract(  # type: ignore[arg-type]
            engine, "https://example.com/user"
        )
        self.assertEqual(report["canonical"], "https://example.com/profile")
        self.assertEqual(report["metadata"]["og:title"], "Example OG")


class BreachCheckerTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_lookup_is_unknown_not_no_match(self) -> None:
        engine = FakeEngine(ProbeResult(url="", error="offline"))
        report = await breach_checker.check_identifier(engine, "person@example.com")  # type: ignore[arg-type]
        self.assertIsNone(report["k_anonymity"]["exposed"])
        self.assertNotIn("sha1", report["k_anonymity"]["candidates"][0])

    async def test_successful_k_anonymity_match(self) -> None:
        identifier = "person@example.com"
        suffix = sha1_hex(identifier)[5:]
        engine = FakeEngine(ProbeResult(url="", status=200, body=f"{suffix}:3\n"))
        report = await breach_checker.check_identifier(engine, identifier)  # type: ignore[arg-type]
        self.assertTrue(report["k_anonymity"]["exposed"])
        self.assertEqual(report["k_anonymity"]["max_occurrences"], 3)


if __name__ == "__main__":
    unittest.main()
