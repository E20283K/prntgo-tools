"""Follow-up changes to a finished AI design job (same Claude session, new job version)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import auth, jobs
from app.api import app
from app.services import claude_design_service as cds


def _stream(**overrides):
    result = {
        "returncode": 0,
        "cancelled": False,
        "timed_out": False,
        "is_error": False,
        "result_text": "Nom kattalashtirildi.",
        "last_text": "Nom kattalashtirildi.",
        "cost_usd": None,
        "num_turns": 2,
        "session_id": "sess-2",
        "raw_lines": [],
    }
    return {**result, **overrides}


class TestRefineDesign(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(jobs, "JOBS_DIR", Path(tmp.name)),
            mock.patch.object(cds, "ensure_claude_workspace"),
            mock.patch.object(cds, "_ensure_dual_outputs", return_value=[]),
            mock.patch.object(cds.shutil, "which", return_value="claude"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.parent_id, parent_dir = jobs.create_job("vcraft")
        self.parent_out = parent_dir / "outputs"
        for name in ("design.pdf", "design.vectorcraft", "back.pdf"):
            (self.parent_out / name).write_text(f"old {name}")
        jobs.save_job_meta(
            self.parent_id,
            {
                "job_id": self.parent_id,
                "tool": "vcraft",
                "prompt": "Asal stikeri",
                "claude_session_id": "sess-1",
                "outputs": ["back.pdf", "design.pdf", "design.vectorcraft"],
            },
        )
        self.commands = []

    def _fake_claude(self, *replies):
        """Each reply is (files_to_write, stream) for one CLI invocation."""
        queue = list(replies)

        def run_streaming(cmd, env, run):
            self.commands.append(cmd)
            files, stream = queue.pop(0)
            out_dir = jobs.get_job_dir(run.job_id) / "outputs"
            for name, content in files.items():
                (out_dir / name).write_text(content)
            return stream

        return mock.patch.object(cds, "_run_claude_streaming", side_effect=run_streaming)

    def _outputs(self, job_id):
        out_dir = jobs.get_job_dir(job_id) / "outputs"
        return {p.name: p.read_text() for p in out_dir.iterdir() if p.suffix != ".zip"}

    def test_resumes_session_and_keeps_parent_version(self):
        changed = {"design.pdf": "new pdf", "design.vectorcraft": "new vc"}
        with self._fake_claude((changed, _stream())):
            result = cds.run_ai_design_refine(self.parent_id, "Nomni kattaroq qil")

        cmd = self.commands[0]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "sess-1")
        self.assertIn("--fork-session", cmd)
        self.assertIn("Nomni kattaroq qil", cmd[2])
        self.assertEqual(
            self._outputs(result["job_id"]),
            {**changed, "back.pdf": "old back.pdf"},
        )
        self.assertEqual((self.parent_out / "design.pdf").read_text(), "old design.pdf")
        meta = jobs.load_job_meta(result["job_id"])
        self.assertEqual(meta["claude_session_id"], "sess-2")
        self.assertEqual(meta["parent_job_id"], self.parent_id)

    def test_falls_back_to_new_session_when_resume_fails(self):
        gone = _stream(returncode=1, is_error=True, result_text="", last_text="", session_id=None)
        with self._fake_claude(({}, gone), ({"design.pdf": "new pdf"}, _stream())):
            result = cds.run_ai_design_refine(self.parent_id, "Fonni ko'k qil")

        self.assertEqual(len(self.commands), 2)
        self.assertNotIn("--resume", self.commands[1])
        self.assertIn("Asal stikeri", self.commands[1][2])
        outputs = self._outputs(result["job_id"])
        self.assertEqual(outputs["design.pdf"], "new pdf")
        # A half-updated pair must not keep the stale counterpart
        self.assertNotIn("design.vectorcraft", outputs)

    def test_answer_without_changes_keeps_files(self):
        with self._fake_claude(({}, _stream())):
            result = cds.run_ai_design_refine(self.parent_id, "Qaysi shrift ishlatildi?")
        self.assertEqual(set(self._outputs(result["job_id"])), {"back.pdf", "design.pdf", "design.vectorcraft"})
        self.assertTrue(any("o'zgarmadi" in n for n in result["conversion_notes"]))

    def test_rejects_non_design_job(self):
        other_id, _ = jobs.create_job("label_imp")
        with self.assertRaises(ValueError):
            cds.run_ai_design_refine(other_id, "o'zgartir")

    def test_endpoint_starts_a_run(self):
        with (
            mock.patch.object(auth, "is_auth_enabled", return_value=False),
            mock.patch.object(cds, "start_ai_design_run", return_value={"run_id": "r1"}) as start,
        ):
            res = TestClient(app).post(
                f"/api/ai-design/jobs/{self.parent_id}/refine/start",
                data={"prompt": "kattaroq"},
            )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIs(start.call_args.kwargs["job_fn"], cds.run_ai_design_refine)
        self.assertEqual(start.call_args.kwargs["parent_job_id"], self.parent_id)


class TestSessionIdCapture(unittest.TestCase):
    def test_reads_session_id_from_stream(self):
        script = 'print(\'{"type":"system","subtype":"init","session_id":"abc"}\')'
        with mock.patch.object(cds, "CLAUDE_WORKSPACE_DIR", Path(tempfile.gettempdir())):
            out = cds._run_claude_streaming(
                [sys.executable, "-c", script], None, cds.GenerationRun()
            )
        self.assertEqual(out["session_id"], "abc")


if __name__ == "__main__":
    unittest.main()
