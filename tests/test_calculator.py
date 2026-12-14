"""The calculator reads arithmetic, refuses everything else, and runs nothing."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.calculator import MAX_EXPRESSION, CalculatorError, evaluate, format_result
from intelligence.ui.server import UiServer


class CalculatorTests(unittest.TestCase):
    def test_the_four_operations_and_their_order(self) -> None:
        self.assertEqual(evaluate("1+2"), "3")
        self.assertEqual(evaluate("2+3*4"), "14")
        self.assertEqual(evaluate("(2+3)*4"), "20")
        self.assertEqual(evaluate("10-4-3"), "3")
        self.assertEqual(evaluate("10/4"), "2.5")

    def test_powers_and_remainders(self) -> None:
        self.assertEqual(evaluate("2**10"), "1024")
        self.assertEqual(evaluate("7%3"), "1")
        self.assertEqual(evaluate("2**3**2"), "512")

    def test_a_minus_in_front_is_understood(self) -> None:
        self.assertEqual(evaluate("-5+3"), "-2")
        self.assertEqual(evaluate("--5"), "5")

    def test_decimals_read_the_way_a_person_writes_them(self) -> None:
        self.assertEqual(evaluate("0.1+0.2"), "0.3")
        self.assertEqual(evaluate("1/3"), "0.3333333333")

    def test_dividing_by_zero_is_refused(self) -> None:
        for bad in ("1/0", "5%0", "1/(2-2)"):
            with self.subTest(bad=bad), self.assertRaises(CalculatorError):
                evaluate(bad)

    def test_a_letter_or_a_call_is_refused_before_any_arithmetic(self) -> None:
        for bad in ("abc", "__import__('os')", "1+open('x')", "2+print(1)", "'a'*3"):
            with self.subTest(bad=bad), self.assertRaises(CalculatorError):
                evaluate(bad)

    def test_an_expression_that_is_not_finished_is_refused(self) -> None:
        for bad in ("", "   ", "1+", "(1+2", "1+2)", "2**", "*3", "1..2"):
            with self.subTest(bad=bad), self.assertRaises(CalculatorError):
                evaluate(bad)

    def test_a_very_long_expression_is_refused(self) -> None:
        with self.assertRaises(CalculatorError):
            evaluate("1+" * (MAX_EXPRESSION // 2 + 5) + "1")

    def test_brackets_that_nest_too_deep_are_refused(self) -> None:
        with self.assertRaises(CalculatorError):
            evaluate("(" * 30 + "1" + ")" * 30)

    def test_a_result_that_is_not_a_number_is_refused(self) -> None:
        with self.assertRaises(CalculatorError):
            evaluate("9" * 60 + "**" + "9" * 60)

    def test_a_result_is_written_without_trailing_zeros(self) -> None:
        self.assertEqual(format_result(3.0), "3")
        self.assertEqual(format_result(2.5), "2.5")
        self.assertEqual(format_result(-0.25), "-0.25")


class CalculatorRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.server = UiServer(port=0, files=FilesService(Path(self._temp.name)))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def post(self, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/calculator",
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/calculator", timeout=10) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("الحاسبة", body)

    def test_an_expression_comes_back_with_its_result(self) -> None:
        with self.post({"expression": "2+3*4"}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["result"], "14")
        self.assertEqual(payload["expression"], "2+3*4")

    def test_a_refusal_says_why_and_carries_no_result(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post({"expression": "1/0"})
        self.assertEqual(caught.exception.code, 400)
        body = json.loads(caught.exception.read().decode("utf-8"))
        self.assertNotIn("result", body)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/calculator",
            data=json.dumps({"expression": "1+1"}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
