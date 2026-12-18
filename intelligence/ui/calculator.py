# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""A calculator that reads arithmetic and never runs a program.

``eval`` is not used here and never will be: the expression is split into numbers
and operators by this module, and a small parser folds them with the usual
precedence. Anything that is not a number, an operator, a bracket or a space is
refused before any arithmetic happens, the expression is capped in length, and a
result that is not a finite number is refused instead of shown.

Nothing is stored: a calculation lives on the page that made it.
"""
from __future__ import annotations

MAX_EXPRESSION = 200
MAX_DEPTH = 20
OPERATORS = "+-*/%()"
POWER = "**"


class CalculatorError(RuntimeError):
    """Raised when an expression cannot be read or its result cannot be shown."""


def evaluate(expression: object) -> str:
    """Read one expression and return its result as text, or say why not."""
    text = str(expression or "").strip()
    if not text:
        raise CalculatorError("اكتب العملية الأول")
    if len(text) > MAX_EXPRESSION:
        raise CalculatorError("العملية طويلة أوي")
    tokens = _tokens(text)
    value = _Parser(tokens).parse()
    if value != value or value in (float("inf"), float("-inf")):
        raise CalculatorError("الناتج مش رقم أقدر أعرضه")
    return format_result(value)


def format_result(value: float) -> str:
    """A number a person reads: no trailing zeros, and no exponent for small ones."""
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return text or "0"


def _tokens(text: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == " ":
            index += 1
            continue
        if character.isdigit() or character == ".":
            start = index
            seen_dot = False
            while index < len(text) and (text[index].isdigit() or text[index] == "."):
                if text[index] == ".":
                    if seen_dot:
                        raise CalculatorError("فيه نقطتين في رقم واحد")
                    seen_dot = True
                index += 1
            tokens.append(text[start:index])
            continue
        if character == "*" and text[index:index + 2] == POWER:
            tokens.append(POWER)
            index += 2
            continue
        if character in OPERATORS:
            tokens.append(character)
            index += 1
            continue
        raise CalculatorError("فيه حرف مش بتاع حساب في العملية")
    if not tokens:
        raise CalculatorError("اكتب العملية الأول")
    return tokens


class _Parser:
    """Numbers, brackets, and the four operators with ``**`` on top."""

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.position = 0
        self.depth = 0

    def parse(self) -> float:
        value = self._sum()
        if self.position != len(self.tokens):
            raise CalculatorError("العملية فيها قوس أو رقم زيادة")
        return value

    def _peek(self) -> str | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def _take(self) -> str:
        token = self._peek()
        if token is None:
            raise CalculatorError("العملية ناقصة")
        self.position += 1
        return token

    def _sum(self) -> float:
        value = self._product()
        while self._peek() in ("+", "-"):
            operator = self._take()
            right = self._product()
            value = value + right if operator == "+" else value - right
        return value

    def _product(self) -> float:
        value = self._power()
        while self._peek() in ("*", "/", "%"):
            operator = self._take()
            right = self._power()
            if operator == "*":
                value = value * right
            elif operator == "/":
                if right == 0:
                    raise CalculatorError("مش قسمة على صفر")
                value = value / right
            else:
                if right == 0:
                    raise CalculatorError("مش باقي قسمة على صفر")
                value = value % right
        return value

    def _power(self) -> float:
        value = self._unary()
        if self._peek() == POWER:
            self._take()
            exponent = self._power()
            try:
                value = float(value ** exponent)
            except (OverflowError, ZeroDivisionError) as error:
                raise CalculatorError("الناتج مش رقم أقدر أعرضه") from error
            if abs(exponent) > 1000:
                raise CalculatorError("الأس ده كبير أوي")
        return value

    def _unary(self) -> float:
        if self._peek() == "-":
            self._take()
            return -self._unary()
        if self._peek() == "+":
            self._take()
            return self._unary()
        return self._atom()

    def _atom(self) -> float:
        token = self._take()
        if token == "(":
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise CalculatorError("الأقواس متداخلة أكتر من اللازم")
            value = self._sum()
            if self._take() != ")":
                raise CalculatorError("فيه قوس مش مقفول")
            self.depth -= 1
            return value
        if token in (")", POWER) or token in OPERATORS:
            raise CalculatorError("العملية مش مكتوبة صح")
        try:
            return float(token)
        except ValueError as error:
            raise CalculatorError("فيه رقم مش مفهوم") from error


__all__ = ["CalculatorError", "MAX_EXPRESSION", "MAX_DEPTH", "evaluate", "format_result"]
