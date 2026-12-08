import ast
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("sandbox_normalize", Path("deploy/sandbox/normalize.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.mark.parametrize("value", ["long text " * 30, "Unicode ü and 'quotes'\\escape\n" * 10])
def test_long_literal_preserves_exact_ast_and_value(value):
    source = "message = " + repr(value) + "\n"
    result = module.wrap_literals(source, {1}, 100)
    assert result != source
    assert ast.dump(ast.parse(result)) == ast.dump(ast.parse(source))
    assert ast.literal_eval(ast.parse(result).body[0].value) == value


def test_fstrings_and_invalid_syntax_are_not_rewritten():
    for source in ['value = f"{call()}"\n', "value = Bad Syntax\n"]:
        assert module.wrap_literals(source, {1}, 100) == source


def test_adjacent_string_group_is_rewritten_together():
    source = 'message = (\n    "short "\n    ' + repr("long string " * 15) + "\n)\n"
    result = module.wrap_literals(source, {3}, 100)
    assert result != source
    assert ast.dump(ast.parse(result)) == ast.dump(ast.parse(source))
