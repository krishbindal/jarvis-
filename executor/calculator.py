# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Modified for JARVIS. Limit evaluation costs and reject nonfinite results.
"""Calculator tool — safe math evaluation via ``ast`` module."""

from __future__ import annotations

import ast
import math
import operator

# Allowed binary operators
_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

# Allowed unary operators
_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

# Allowed math functions (safe subset)
_MATH_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "ln": math.log,  # alias: ln(x) == log(x)
    "log10": math.log10,
    "log2": math.log2,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "pi": math.pi,
    "e": math.e,
    "ceil": math.ceil,
    "floor": math.floor,
}


def _bounded(value):
    if type(value) is int and value.bit_length() <= 1024:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError("Result outside supported range")


def _safe_eval_node(node):
    if isinstance(node, ast.Constant):
        return _bounded(node.value)
    if isinstance(node, ast.Name):
        return _bounded(_MATH_FUNCS.get(node.id))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
        return _bounded(_UNARYOPS[type(node.op)](_safe_eval_node(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _safe_eval_node(node.left)
        right = _safe_eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1024:
            raise ValueError("Exponent too large")
        return _bounded(_BINOPS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        func = _MATH_FUNCS.get(node.func.id)
        if callable(func) and len(node.args) <= 16:
            args = [_safe_eval_node(arg) for arg in node.args]
            if func is round and len(args) == 2 and abs(args[1]) > 100:
                raise ValueError("Precision too large")
            return _bounded(func(*args))
    raise ValueError("Unsupported expression")


def calculate(expression):
    """Evaluate only arithmetic AST nodes. No execution or external services."""
    try:
        if not isinstance(expression, str) or len(expression) > 256 or not expression.isascii() \
                or not expression.isprintable() or "#" in expression:
            raise ValueError("Invalid expression")
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 96:
            raise ValueError("Expression too complex")
        result = _safe_eval_node(tree.body)
    except ZeroDivisionError:
        return {"success": False, "status": "math_error", "message": "Cannot divide by zero."}
    except (ArithmeticError, SyntaxError, TypeError, ValueError, RecursionError):
        return {"success": False, "status": "math_error",
                "message": "Use a short real-number expression such as calculate sqrt(81) + 2^3."}
    return {"success": True, "status": "calculated", "output": str(result),
            "message": f"Result = {result}"}
