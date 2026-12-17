"""Terminal `outputs/` panel: subfolders, path safety and non-Latin filenames."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import pymupdf
from fastapi.testclient import TestClient

from app import auth
from app.api import app
from app.services import claude_design_service as cds

BASE = "/api/ai-design/terminal/outputs"


def _pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=100, height=100)
    data = doc.tobytes()
    doc.close()
    return data


class TestTerminalOutputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.outputs = self.workspace / "outputs"
        (self.outputs / "buyurtma").mkdir(parents=True)
        for patcher in (
            mock.patch.object(cds, "CLAUDE_OUTPUTS_DIR", self.outputs),
            mock.patch.object(auth, "is_auth_enabled", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app)

        self.pdf = _pdf_bytes()
        (self.outputs / "этикетка.pdf").write_bytes(self.pdf)
        (self.outputs / "buyurtma" / "nested.pdf").write_bytes(self.pdf)
        (self.outputs / "buyurtma" / "nested_preview.png").write_bytes(b"png")
        (self.workspace / "secret.txt").write_text("secret")

    def _listed(self):
        return {i["filename"]: i for i in self.client.get(BASE).json()["outputs"]}

    def test_lists_subfolders_with_preview(self):
        items = self._listed()
        self.assertEqual(set(items), {"этикетка.pdf", "buyurtma/nested.pdf"})
        self.assertEqual(
            items["buyurtma/nested.pdf"]["preview_file"], "buyurtma/nested_preview.png"
        )

    def test_download_nested_and_cyrillic(self):
        for name in ("этикетка.pdf", "buyurtma/nested.pdf"):
            url = f"{BASE}/{quote(name)}"
            for query in ("", "?inline=true", "?format=png"):
                with self.subTest(name=name, query=query):
                    self.assertEqual(self.client.get(url + query).status_code, 200)
            self.assertEqual(self.client.get(url).content, self.pdf)

    def test_cannot_escape_outputs(self):
        for name in ("..%2Fsecret.txt", "buyurtma%2F..%2F..%2Fsecret.txt"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(f"{BASE}/{name}").status_code, 404)
                self.client.delete(f"{BASE}/{name}")
        with self.assertRaises(FileNotFoundError):
            cds.get_terminal_output_path(str(self.workspace / "secret.txt"))
        self.assertTrue((self.workspace / "secret.txt").is_file())

    def test_delete_nested_removes_preview(self):
        left = self.client.delete(f"{BASE}/buyurtma/nested.pdf").json()["outputs"]
        self.assertEqual([i["filename"] for i in left], ["этикетка.pdf"])
        self.assertFalse((self.outputs / "buyurtma" / "nested_preview.png").exists())

    def test_promote_nested_copies_siblings(self):
        (self.outputs / "buyurtma" / "nested.svg").write_text("<svg/>")
        with (
            mock.patch.object(cds, "create_job", return_value=("job", self.workspace / "job")),
            mock.patch.object(cds, "_ensure_dual_outputs", return_value=[]),
            mock.patch.object(cds, "_collect_job_outputs_payload", return_value={"output_files": []}),
            mock.patch.object(cds, "save_job_meta"),
        ):
            (self.workspace / "job" / "outputs").mkdir(parents=True)
            res = self.client.post(f"{BASE}/buyurtma/nested.pdf/to-job")
        self.assertEqual(res.status_code, 200)
        copied = {p.name for p in (self.workspace / "job" / "outputs").iterdir()}
        self.assertEqual(copied, {"nested.pdf", "nested.svg"})


if __name__ == "__main__":
    unittest.main()
