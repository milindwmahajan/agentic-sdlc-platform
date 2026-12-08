"""Conservative long-literal wrapping; accept only identical Python ASTs."""

import ast
import io
import tokenize


def wrap_literals(source: str, rows: set[int], width: int) -> str:
    try:
        before = ast.dump(ast.parse(source), include_attributes=False)
        lines = source.splitlines(keepends=True)
        offsets = [0]
        for line in lines:
            offsets.append(offsets[-1] + len(line))
        changes = []
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        index = 0
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if token.type != tokenize.STRING:
                continue
            group = [token]
            cursor = index
            while cursor < len(tokens):
                if tokens[cursor].type == tokenize.NL:
                    cursor += 1
                    continue
                if tokens[cursor].type == tokenize.STRING:
                    group.append(tokens[cursor])
                    index = cursor + 1
                    cursor += 1
                    continue
                break
            if not any(t.start[0] in rows for t in group):
                continue
            values = [ast.literal_eval(t.string) for t in group]
            if not all(isinstance(v, str) for v in values):
                continue
            value = "".join(values)
            if len(value) < 2:
                continue
            row, column = token.start
            original_line = lines[row - 1]
            indent = original_line[: len(original_line) - len(original_line.lstrip())]
            padding = indent + "    "
            size = max(8, min(40, width - len(padding) - 4))
            chunks = [repr(value[i : i + size]) for i in range(0, len(value), size)]
            replacement = "(\n" + "".join(padding + chunk + "\n" for chunk in chunks) + indent + ")"
            end_row, end_column = group[-1].end
            changes.append((offsets[row - 1] + column, offsets[end_row - 1] + end_column, replacement))
        result = source
        for start, end, replacement in reversed(changes):
            result = result[:start] + replacement + result[end:]
        if ast.dump(ast.parse(result), include_attributes=False) == before:
            return result
    except (SyntaxError, ValueError, TypeError, tokenize.TokenError):
        pass
    return source
