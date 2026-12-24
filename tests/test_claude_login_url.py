"""Unit tests for Claude OAuth URL extraction and ANSI/OSC 8 sanitization."""

from __future__ import annotations

import unittest

from app.services import claude_design_service as cds


class TestClaudeOAuthUrlExtraction(unittest.TestCase):
    def test_osc8_bel_hyperlink_exact_regression(self) -> None:
        url = "https://claude.ai/oauth/authorize?z-B7khANto1DZhdrGIkzTN1ak8SlP73kmjsGFoGcQXdsA"
        raw = f"Browser didn't open? Use the url below to sign in:\r\n\x1b]8;;{url}\x07{url}\x1b]8;;\x07\r\n"

        stripped = cds._strip_ansi(raw)
        self.assertNotIn("\x07", stripped)
        self.assertNotIn("8;;", stripped)
        self.assertIn(url, stripped)
        self.assertEqual(stripped.count(url), 1)

        extracted = cds._extract_claude_oauth_url(raw)
        self.assertEqual(extracted, url)

    def test_osc8_st_with_params_and_label(self) -> None:
        url = (
            "https://auth.claude.com/oauth/authorize?code=true"
            "&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e"
            "&response_type=code"
            "&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback"
            "&state=abc_123-XYZ"
        )
        raw = f"\x1b]8;id=login;{url}\x1b\\\x1b[36mClick here to sign in\x1b[0m\x1b]8;;\x1b\\\r\n"

        self.assertEqual(cds._strip_ansi(raw).strip(), "Click here to sign in")
        self.assertEqual(cds._extract_claude_oauth_url(raw), url)

    def test_osc8_wrapped_display_lines(self) -> None:
        url = (
            "https://claude.ai/oauth/authorize?code=true"
            "&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e"
            "&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback"
            "&code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
            "&code_challenge_method=S256"
            "&state=state123"
        )
        raw = (
            f"\x1b]8;;{url}\x07https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a\x1b]8;;\x07\r\n"
            f"\x1b]8;;{url}\x07-e61b-44d9-88ed-5944d1962f5e&redirect_uri=...\x1b]8;;\x07\r\n"
        )
        self.assertEqual(cds._extract_claude_oauth_url(raw), url)

    def test_streaming_chunk_split_mid_osc8_and_mid_plain_url(self) -> None:
        full_url = "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e&state=xyz"

        # Split inside OSC 8 sequence
        part1 = "Visit: \x1b]8;;https://claude.ai/oauth/authorize?code=true&client_id=9d1c"
        part2 = f"250a-e61b-44d9-88ed-5944d1962f5e&state=xyz\x07{full_url}\x1b]8;;\x07\r\n"
        self.assertIsNone(cds._extract_claude_oauth_url(part1, final=False))
        self.assertNotIn("8;;", cds._strip_ansi(part1))
        self.assertEqual(cds._extract_claude_oauth_url(part1 + part2, final=False), full_url)

        # Split inside plain-text URL without trailing delimiter
        plain1 = "Visit: https://claude.ai/oauth/authorize?code=true&client_id=9d1c"
        plain2 = "250a-e61b-44d9-88ed-5944d1962f5e&state=xyz\r\n"
        self.assertIsNone(cds._extract_claude_oauth_url(plain1, final=False))
        self.assertEqual(cds._extract_claude_oauth_url(plain1 + plain2, final=False), full_url)

    def test_wrapped_plain_text_full_url_and_no_prose_join(self) -> None:
        raw = (
            "If the browser didn't open, visit:\r\n"
            "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-\r\n"
            "5944d1962f5e&response_type=code&redirect_uri=https%3A%2F%2Fplatform.claude.com\r\n"
            "%2Foauth%2Fcode%2Fcallback&state=z-B7khANto1DZhdrGIkzTN1ak8SlP73kmjsGFoGcQXdsA\r\n"
            "Waiting...\r\n"
            "Paste code here if prompted >\r\n"
        )
        expected = (
            "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-"
            "5944d1962f5e&response_type=code&redirect_uri=https%3A%2F%2Fplatform.claude.com"
            "%2Foauth%2Fcode%2Fcallback&state=z-B7khANto1DZhdrGIkzTN1ak8SlP73kmjsGFoGcQXdsA"
        )
        self.assertEqual(cds._extract_claude_oauth_url(raw), expected)

    def test_short_url_does_not_join_following_word(self) -> None:
        url = "https://claude.ai/oauth/authorize?z-B7khANto1DZhdrGIkzTN1ak8SlP73kmjsGFoGcQXdsA"
        raw = f"{url}\nReady\n"
        self.assertEqual(cds._extract_claude_oauth_url(raw), url)

    def test_ignores_docs_and_prefers_remote_code_callback_over_localhost(self) -> None:
        localhost_url = (
            "https://claude.ai/oauth/authorize?client_id=9d1c250a&redirect_uri="
            "http%3A%2F%2Flocalhost%3A54545%2Fcallback&state=aaa"
        )
        manual_url = (
            "https://claude.ai/oauth/authorize?code=true&client_id=9d1c250a&redirect_uri="
            "https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback&state=bbb"
        )
        raw = (
            f"Help: https://docs.anthropic.com/en/docs/claude-code Login: {localhost_url}\n"
            f"Manual: {manual_url}\n"
        )
        self.assertEqual(cds._extract_claude_oauth_url(raw), manual_url)

    def test_clean_login_output_lines_strips_osc_and_spinner_cr(self) -> None:
        url = "https://claude.ai/oauth/authorize?z-B7khANto1DZhdrGIkzTN1ak8SlP73kmjsGFoGcQXdsA"
        raw = (
            "\x1b]0;Claude Code\x07"
            "⠋ Opening browser...\r⠙ Opening browser...\rBrowser didn't open.\r\n"
            f"\x1b]8;;{url}\x07{url}\x1b]8;;\x07\r\n"
        )
        lines = cds._clean_login_output_lines(raw)
        self.assertEqual(lines, ["Browser didn't open.", url])

    def test_stale_process_cannot_overwrite_active_login_session(self) -> None:
        class _DummyProc:
            pass

        old_proc = _DummyProc()
        new_proc = _DummyProc()
        orig_proc = cds._LOGIN_SESSION.proc
        orig_url = cds._LOGIN_SESSION.oauth_url
        orig_lines = list(cds._LOGIN_SESSION.output_lines)
        try:
            with cds._LOGIN_SESSION.lock:
                cds._LOGIN_SESSION.proc = new_proc  # type: ignore[assignment]
                cds._LOGIN_SESSION.oauth_url = "https://claude.ai/oauth/authorize?new_token"
                cds._LOGIN_SESSION.output_lines = ["new"]

            cds._update_login_session_from_raw(
                old_proc,  # type: ignore[arg-type]
                "https://claude.ai/oauth/authorize?old_token\n",
                final=True,
            )

            with cds._LOGIN_SESSION.lock:
                self.assertEqual(cds._LOGIN_SESSION.oauth_url, "https://claude.ai/oauth/authorize?new_token")
                self.assertEqual(cds._LOGIN_SESSION.output_lines, ["new"])
        finally:
            with cds._LOGIN_SESSION.lock:
                cds._LOGIN_SESSION.proc = orig_proc
                cds._LOGIN_SESSION.oauth_url = orig_url
                cds._LOGIN_SESSION.output_lines = orig_lines


if __name__ == "__main__":
    unittest.main()
