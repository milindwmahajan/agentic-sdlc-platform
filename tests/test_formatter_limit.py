import json

from sdlc_platform.live import policy, sandbox


def test_only_formatter_can_return_a_large_escaped_file_map():
    files = {"main.py": "a" * 380_198, "test.py": "🚀" * 2200}
    encoded = json.dumps({"files": files}).encode()
    assert sandbox.output_limit(None) == sandbox.output_limit({"tiny.py": "x"}) == 400_000
    assert len(encoded) > 400_000
    assert sandbox.output_limit(files) == len(encoded) + sandbox.FORMAT_OVERHEAD_BYTES


def test_formatter_limit_is_capped_even_for_high_expansion_json(monkeypatch):
    monkeypatch.setattr(policy, "MAX_REPO_BYTES", 500_000)
    assert sandbox.output_limit({"file.py": "\x00" * 250_000}) == 1_000_000
