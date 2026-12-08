"""Conservative checks for statically provable pilot test contradictions.

This is not a general Python interpreter or a proof of acceptance coverage.
Only straight-line literal POST /tasks examples with direct response assertions
are checked. Unknown expressions are left to sandbox tests and human review.
"""

import ast
import re

from .policy import GateError


def validate_title_examples(changes, criteria):
    # Activate only when the approved requirement explicitly requests this rule.
    contract = " ".join(criteria).lower()
    if not (
        re.search(r"trim\w* (?:outer|leading/trailing) whitespace", contract)
        and "preserve internal whitespace" in contract
    ):
        return
    for change in changes.files:
        try:
            tree = ast.parse(change.content)
        except SyntaxError:
            continue  # Syntax errors are handled by the existing preflight gate.
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            literals, responses = {}, {}
            for statement in function.body:
                if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
                    target = statement.targets[0]
                    if not isinstance(target, ast.Name):
                        break
                    value = statement.value
                    literals.pop(target.id, None)
                    responses.pop(target.id, None)
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        literals[target.id] = value.value
                    elif (
                        isinstance(value, ast.Call)
                        and isinstance(value.func, ast.Attribute)
                        and value.func.attr == "post"
                        and value.args
                        and isinstance(value.args[0], ast.Constant)
                        and value.args[0].value == "/tasks"
                    ):
                        body = next((kw.value for kw in value.keywords if kw.arg == "json"), None)
                        if isinstance(body, ast.Dict):
                            for key, item in zip(body.keys, body.values):
                                if isinstance(key, ast.Constant) and key.value == "title":
                                    literal = (
                                        literals.get(item.id)
                                        if isinstance(item, ast.Name)
                                        else (item.value if isinstance(item, ast.Constant) else None)
                                    )
                                    if isinstance(literal, str) and 1 <= len(literal.strip()) <= 120:
                                        responses[target.id] = literal.strip()
                elif isinstance(statement, ast.Assert):
                    test = statement.test
                    if not (
                        isinstance(test, ast.Compare)
                        and len(test.ops) == 1
                        and isinstance(test.ops[0], ast.Eq)
                    ):
                        continue
                    left, right = test.left, test.comparators[0]
                    if isinstance(left, ast.Constant):
                        left, right = right, left
                    if not (
                        isinstance(left, ast.Subscript)
                        and isinstance(left.slice, ast.Constant)
                        and left.slice.value == "title"
                        and isinstance(right, ast.Constant)
                        and isinstance(right.value, str)
                    ):
                        continue
                    call = left.value
                    if not (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "json"
                        and isinstance(call.func.value, ast.Name)
                    ):
                        continue
                    expected = responses.get(call.func.value.id)
                    if expected is not None and right.value != expected:
                        raise GateError(
                            f"Acceptance contract contradiction at {change.path}:{statement.lineno}: "
                            "expected title must trim outer whitespace and preserve internal whitespace; "
                            "review the test expectation before changing application behavior"
                        )
                else:
                    # Do not infer values across branches, loops or arbitrary expression side effects.
                    break
