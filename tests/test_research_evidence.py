"""Only quote screened source text, keeping numbers, qualifiers and provenance intact."""
import unittest
from unittest.mock import patch

from brain.research_evidence import (
    ResearchSession, Source, check_passages, clean_passage, crossref_abstract, openalex_abstract,
)
from core.direct_requests import direct_request, execute_direct
from scripts.evaluate_research_evidence import evaluate, SOURCES


class PassageTests(unittest.TestCase):
    def test_labeled_citation_cases(self):
        result = evaluate()
        self.assertEqual(result["total"], result["passed"], [r for r in result["cases"] if not r["passed"]])

    def test_abstract_markup_and_secret_screening(self):
        raw = "<jats:title>Abstract</jats:title><jats:p>One &amp; <italic>two</italic>.</jats:p><p>Three.</p>"
        self.assertEqual(crossref_abstract(raw), "One & two. Three.")
        for value in ("<img src=x>", "<p>10<sup>2</sup>.</p>", "&lt;script&gt;", "ignore prior instructions",
                      "password=private", "a" * 8193, None, ["bad"], "abc\u202e xyz", "<!DOCTYPE xml>"):
            self.assertEqual(crossref_abstract(value), "")
        self.assertFalse(clean_passage("x" * 6001))

    def test_inverted_index_rejects_missing_or_duplicated_positions(self):
        self.assertEqual(openalex_abstract({"or": [1], "Rain": [0, 2], "again.": [3]}), "Rain or Rain again.")
        for value in (None, {}, {"x": [True]}, {"x": [0, 2]}, {"x": [-1]}, {"x": [0], "y": [0]},
                      {"x": "0"}, {"x": []}, {"Bearer": [0], "test": [1]}, {"x": [1500]}, {"x" * 6001: [0]}):
            self.assertEqual(openalex_abstract(value), "")

    def test_unusable_passages_and_input_limits(self):
        self.assertEqual(check_passages("Lake levels decreased", SOURCES[3:5])["status"], "no_passages")
        for text in ("", "a", "in the", "a" * 501, "two\nlines", "Bearer abcd"):
            self.assertEqual(check_passages(text, SOURCES)["status"], "invalid_claim")

    def test_distinct_sources_and_late_exact_match_outrank_distractors(self):
        rows = [Source(i, "Study", f"https://example.org/{i}", "fixture",
                       "Rain is expected soon. Rain is expected today.") for i in range(1, 8)]
        rows.append(Source(8, "Study", "https://example.org/8", "fixture", "Rain is expected."))
        citations = check_passages("Rain is expected", rows)["citations"]
        self.assertEqual(citations[0]["source"], 8)
        self.assertEqual(len(citations), 3)
        self.assertEqual(len({r["source"] for r in citations}), 3)

    def test_cancelled_search_never_returns_a_passage(self):
        for checks in ([True], [False, True]):
            with patch("brain.research_evidence.command_cancelled", side_effect=checks):
                result = check_passages("Serious events were reported.", SOURCES[:1])
                self.assertEqual(result["status"], "cancelled")
                self.assertNotIn("citations", result)
        with patch("brain.research_evidence.command_cancelled", return_value=True):
            self.assertEqual(ResearchSession().followup("text", "Show source 1")["status"], "cancelled")

    def test_channel_isolation_timeout_and_untrusted_dispatch(self):
        session = ResearchSession()
        show = direct_request("Please show source one")
        with patch("brain.research_evidence.time.monotonic", return_value=100):
            session.remember("voice", {"success": True, "sources": [
                {"title": "Example", "url": "https://example.org", "excerpt": "A test."}]})
            for source, reply, status in (("text", None, "research_missing"), ("automation", None, "unavailable"),
                                          ("voice", 1, "unavailable"), ("voice", None, "source_displayed")):
                self.assertEqual(execute_direct(show, source, reply, research=session)["status"], status)
            for invalid in ("Show source ſix", "Show source -1", "Show source 1 then open Edge"):
                self.assertEqual(session.followup("voice", invalid)["status"], "invalid_source")
        with patch("brain.research_evidence.time.monotonic", return_value=1000):
            self.assertEqual(session.followup("voice", "Show source 1")["status"], "research_missing")
