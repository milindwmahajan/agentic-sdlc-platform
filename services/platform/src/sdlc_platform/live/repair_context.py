"""Static, read-only observations for repair; never execute candidate code."""

import ast


def candidate_hazards(files):
    trees = {}
    for path, source in files.items():
        if path.endswith(".py"):
            try:
                trees[path] = ast.parse(source)
            except SyntaxError:
                continue  # Syntax errors already have sandbox diagnostics.
    imports = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imports.setdefault((node.module, alias.name), set()).add(path)
    findings = []
    seen = set()
    for path, tree in trees.items():
        module = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                globals_used = {
                    name for child in ast.walk(node) if isinstance(child, ast.Global) for name in child.names
                }
                for child in ast.walk(node):
                    if isinstance(child, ast.Assign):
                        for target in child.targets:
                            if (
                                isinstance(target, ast.Name)
                                and target.id in globals_used
                                and (module, target.id) in imports
                                and (path, target.id) not in seen
                            ):
                                seen.add((path, target.id))
                                findings.append(
                                    {
                                        "code": "rebound-imported-state",
                                        "path": path,
                                        "line": child.lineno,
                                        "guidance": f"{target.id} is reassigned by this function but other modules "
                                        "imported the previous object. Adding a lock does not update those references. "
                                        "For a reset, clear the existing collection under the same lock, or consistently "
                                        "access state through the owning module/app instance. Preserve isolation and "
                                        "capacity assertions; do not add unrelated routes.",
                                        "referencing_files": sorted(imports[(module, target.id)]),
                                    }
                                )
            if (
                path.startswith("tests/")
                and isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and any(0xD800 <= ord(char) <= 0xDFFF for char in node.value)
            ):
                findings.append(
                    {
                        "code": "surrogate-test-literal",
                        "path": path,
                        "line": node.lineno,
                        "guidance": "This Python literal contains surrogate code points. A UTF-16 surrogate "
                        "pair is two Python characters, not one emoji. For valid emoji boundary tests use an "
                        "actual Unicode scalar or an eight-digit Python escape (for example U+0001F680). "
                        "Keep 120 accepted/121 rejected code-point assertions; do not weaken them. If this is "
                        "intentionally malformed input, explicitly test rejection rather than treating it as valid.",
                    }
                )
    return findings[:20]
