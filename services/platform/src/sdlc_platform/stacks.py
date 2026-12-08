"""Bounded declarative execution stack adapters.

Commands are fixed presets, never repository shell scripts. All behavior for
test detection, normalization, resource limits, prompts, and context indexing
is derived from registered ``StackAdapter`` definitions rather than ad-hoc
branches scattered across modules.
"""

import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

PYTHON = "python-pytest-ruff"
NODE = "node-typescript"
DOTNET = "dotnet-xunit"
JAVA_MAVEN = "java-maven-junit"
ANGULAR = "angular-vitest"

_COMMON_SUPPRESSION_BODY = (
    r"(?:#|//).*?(?:noqa|ruff:|type:\s*ignore|@ts-ignore|@ts-nocheck|@ts-expect-error|eslint-disable)"
)
_COMMON_SUPPRESSION_RE = r"(?m)" + _COMMON_SUPPRESSION_BODY
_DOTNET_SUPPRESSION_RE = (
    r"(?im)(?:#pragma\s+warning\s+disable|\[SuppressMessage|\[(?:Fact|Theory)\s*\([^\]]*Skip\s*=|"
    + _COMMON_SUPPRESSION_BODY
    + ")"
)
_JAVA_SUPPRESSION_RE = (
    r"(?m)(?:@SuppressWarnings\b|@Disabled\b|@Ignore\b|//\s*CHECKSTYLE:OFF|" + _COMMON_SUPPRESSION_BODY + ")"
)
_ANGULAR_SUPPRESSION_RE = (
    r"(?m)(?:\b(?:it|describe)\.skip\s*\(|\bx(?:it|describe)\s*\(|" + _COMMON_SUPPRESSION_BODY + ")"
)

_JS_TS_SYMBOL_RE = r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type|const|let|enum)\s+([A-Za-z_$][\w$]*)"
_CSHARP_SYMBOL_RE = r"^\s*(?:public|internal|protected|private)?\s*(?:sealed|abstract|static|partial)?\s*(?:class|record|interface|struct|enum)\s+([A-Za-z_]\w*)"
_JAVA_SYMBOL_RE = r"^\s*(?:public|protected|private)?\s*(?:final|abstract|static)?\s*(?:class|interface|record|enum)\s+([A-Za-z_]\w*)"


@dataclass(frozen=True)
class ResourceProfile:
    """Bounded Docker resource allocation enforced per sandbox invocation."""

    memory: str = "512m"
    cpus: str = "1"
    pids_limit: int = 128
    tmpfs_size: str = "128m"
    fsize_limit: int = 16777216
    timeout_s: int = 300


_COMPILED_RESOURCE_PROFILE = ResourceProfile(
    memory="2g",
    cpus="2",
    pids_limit=256,
    tmpfs_size="512m",
    fsize_limit=67108864,
    timeout_s=420,
)


def _require_package_json(files: dict[str, str], label: str) -> None:
    try:
        package = json.loads(files["package.json"])
        if not isinstance(package, dict):
            raise TypeError
    except (KeyError, ValueError, TypeError):
        raise ValueError(f"{label} requires a valid package.json object") from None


@dataclass(frozen=True)
class StackAdapter:
    """Declarative specification of a trusted offline repository execution stack."""

    id: str
    display_name: str
    image_env_var: str
    source_suffixes: frozenset[str]
    normalizable_suffixes: frozenset[str]
    manifests: frozenset[str]
    default_allowed_paths: tuple[str, ...]
    default_test_command: tuple[str, ...]
    valid_test_commands: tuple[tuple[str, ...], ...]
    default_lint_command: tuple[str, ...]
    valid_lint_commands: tuple[tuple[str, ...], ...]
    lint_preset_labels: tuple[tuple[str, str], ...]
    preset_summary: str
    default_task_contract: str
    repair_prompt_key: str
    append_guidance_to_repair: bool
    include_python_state_guidance: bool
    allow_test_repair: bool
    test_repair_disabled_message: str
    guidance_summary: str = ""
    test_collection_mode: str = "path"
    suppression_pattern: str = _COMMON_SUPPRESSION_RE
    manifest_suffixes: tuple[str, ...] = ()
    protected_paths: tuple[str, ...] = ()
    symbol_pattern: str | None = None
    resource_profile: ResourceProfile = ResourceProfile()

    def is_test(self, path: str, workspace_root: str = "") -> bool:
        """Return True if *path* belongs to the test suite for this stack."""
        check_path = path
        if workspace_root:
            prefix = workspace_root + "/"
            if not path.startswith(prefix):
                return False
            check_path = path[len(prefix) :]
        posix = PurePosixPath(check_path)
        name = posix.name
        if self.id == PYTHON:
            return check_path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")
        if self.id == DOTNET:
            return name.endswith(".cs") and (
                check_path.startswith("tests/")
                or any(part.endswith(".Tests") for part in posix.parts[:-1])
                or name.endswith(("Tests.cs", "Test.cs"))
            )
        if self.id == JAVA_MAVEN:
            return name.endswith(".java") and (
                check_path.startswith("src/test/") or name.endswith(("Tests.java", "Test.java"))
            )
        if self.id == ANGULAR:
            return name.endswith(".ts") and (
                ".spec." in name or ".test." in name or check_path.startswith("tests/")
            )
        return posix.suffix in self.source_suffixes and (
            check_path.startswith("tests/") or ".test." in name or ".spec." in name
        )

    def is_manifest(self, path: str) -> bool:
        """Return True if *path* is a protected dependency/build manifest."""
        return path in self.manifests or any(path.endswith(suffix) for suffix in self.manifest_suffixes)

    def validate_commands(self, test: list[str], lint: list[str]) -> None:
        """Reject any test/lint command outside this adapter's allowlisted presets."""
        test_t = tuple(test)
        lint_t = tuple(lint)
        if test_t not in self.valid_test_commands or lint_t not in self.valid_lint_commands:
            raise ValueError(
                "Only structured stack-specific test/lint presets are supported; shell commands and npm scripts are forbidden"
            )

    def check_layout(self, files: dict[str, str]) -> None:
        """Validate baseline repository structure before staging or paid execution."""
        if self.id == PYTHON:
            if "pyproject.toml" not in files or not any(self.is_test(p) for p in files):
                raise ValueError("Python adapter requires pyproject.toml and a tests/ Python suite")
            return
        if self.id == NODE:
            _require_package_json(files, "Node adapter")
            if (
                any(PurePosixPath(p).suffix in {".ts", ".tsx", ".mts", ".cts"} for p in files)
                and "tsconfig.json" not in files
            ):
                raise ValueError("TypeScript source requires tsconfig.json")
            if not any(self.is_test(p) for p in files):
                raise ValueError("Node adapter requires *.test.ts/js, *.spec.ts/js or a tests/ suite")
            return
        if self.id == DOTNET:
            if not any(p.endswith((".csproj", ".sln")) for p in files):
                raise ValueError(".NET adapter requires a .csproj or .sln project file")
            if not any(self.is_test(p) for p in files):
                raise ValueError(".NET adapter requires xUnit test files under tests/ or *Tests.cs")
            return
        if self.id == JAVA_MAVEN:
            if "pom.xml" not in files and not any(p.endswith("/pom.xml") for p in files):
                raise ValueError("Java Maven adapter requires pom.xml")
            if not any(self.is_test(p) for p in files):
                raise ValueError("Java Maven adapter requires JUnit test files under src/test/ or *Test.java")
            return
        if self.id == ANGULAR:
            if "angular.json" not in files:
                raise ValueError("Angular adapter requires angular.json")
            _require_package_json(files, "Angular adapter")
            if "tsconfig.json" not in files:
                raise ValueError("Angular adapter requires tsconfig.json")
            if not any(self.is_test(p) for p in files):
                raise ValueError("Angular adapter requires *.spec.ts or *.test.ts test files")
            return
        if not any(self.is_test(p) for p in files):
            raise ValueError(f"{self.display_name} adapter requires matching test files")

    def format_guidance(self, profile: dict) -> str:
        """Return role prompt guidance tailored to this stack and configured preset."""
        lint_cmd = " ".join(profile.get("lint_command", list(self.default_lint_command)))
        if self.id == PYTHON:
            return (
                "Python: pytest tests; Ruff check and formatting. "
                "Add NEW tests/test_*.py; acceptance tests use tests/test_acceptance_*.py."
            )
        if self.id == NODE:
            return (
                "Node/TypeScript: use node:test and node:assert/strict with explicit local imports. "
                "Add NEW tests/*.test.ts or *.test.js; acceptance files use tests/acceptance_*.test.ts/js. "
                "Node 22.14 strips erasable TypeScript types; JSX/TSX, enums, decorators, path aliases and transpilation are unsupported by the native test preset. "
                f"The lint preset is {lint_cmd}. "
                "node --check is syntax validation, not type checking. Never run npm scripts or install dependencies. "
                "Only vetted preinstalled dependencies are available; no shell, network, secrets, test hooks or configuration changes. "
                "Preserve existing tests and independently authored acceptance tests."
            )
        return f"{self.guidance_summary} Active build/lint preset: {lint_cmd}."

    def new_tests_collected(
        self, files: dict[str, str], baseline: dict[str, str], unit: dict, workspace_root: str = ""
    ) -> bool:
        """Verify that every newly generated test file was collected by the offline runner."""
        prefix = workspace_root + "/" if workspace_root else ""
        rel_tests = [
            p[len(prefix) :] if prefix and p.startswith(prefix) else p
            for p in files
            if self.is_test(p, workspace_root) and p not in baseline
        ]
        if self.test_collection_mode == "stem":
            new_tests = {PurePosixPath(p).stem for p in rel_tests}
            collected = {part for module in unit.get("test_modules", []) for part in module.split(".")}
            return bool(new_tests) and new_tests <= collected
        new_tests = set(rel_tests)
        return bool(new_tests) and new_tests <= set(unit.get("test_modules", []))

    def to_public_dict(self, runtime_status: str = "unknown") -> dict:
        """Return non-secret adapter metadata for API discovery and dashboard forms."""
        return {
            "id": self.id,
            "display_name": self.display_name,
            "runtime_status": runtime_status,
            "default_allowed_paths": list(self.default_allowed_paths),
            "default_test_command": list(self.default_test_command),
            "default_lint_command": list(self.default_lint_command),
            "lint_presets": [
                {"value": value, "label": label, "command": list(cmd)}
                for (value, label), cmd in zip(self.lint_preset_labels, self.valid_lint_commands, strict=True)
            ],
            "preset_summary": self.preset_summary,
            "resource_profile": {
                "memory": self.resource_profile.memory,
                "cpus": self.resource_profile.cpus,
                "pids_limit": self.resource_profile.pids_limit,
                "timeout_s": self.resource_profile.timeout_s,
            },
        }


STACK_REGISTRY: dict[str, StackAdapter] = {
    PYTHON: StackAdapter(
        id=PYTHON,
        display_name="Python · pytest + Ruff",
        image_env_var="LIVE_SANDBOX_IMAGE",
        source_suffixes=frozenset({".py"}),
        normalizable_suffixes=frozenset({".py"}),
        manifests=frozenset({"pyproject.toml", "uv.lock", "poetry.lock", "requirements.txt"}),
        default_allowed_paths=("src/**", "tests/test_*.py", "README.md", "docs/**"),
        default_test_command=("pytest", "tests"),
        valid_test_commands=(("pytest", "tests"),),
        default_lint_command=("ruff", "check", "."),
        valid_lint_commands=(("ruff", "check", "."), ("ruff", "check", "src", "tests")),
        lint_preset_labels=(
            ("ruff-root", "Ruff · check ."),
            ("ruff-src-tests", "Ruff · check src tests"),
        ),
        preset_summary="pytest tests; ruff check . (plus format checking).",
        default_task_contract="python-feature-v1",
        repair_prompt_key="repair_python",
        append_guidance_to_repair=False,
        include_python_state_guidance=True,
        allow_test_repair=True,
        test_repair_disabled_message="",
        test_collection_mode="stem",
        suppression_pattern=_COMMON_SUPPRESSION_RE,
        resource_profile=ResourceProfile(),
    ),
    NODE: StackAdapter(
        id=NODE,
        display_name="Node/TypeScript · node:test",
        image_env_var="LIVE_NODE_SANDBOX_IMAGE",
        source_suffixes=frozenset({".js", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}),
        normalizable_suffixes=frozenset({".js", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}),
        manifests=frozenset(
            {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json"}
        ),
        manifest_suffixes=("config.json",),
        default_allowed_paths=("src/**", "tests/**", "README.md", "docs/**"),
        default_test_command=("node", "--test"),
        valid_test_commands=(("node", "--test"),),
        default_lint_command=("node", "--check"),
        valid_lint_commands=(("node", "--check"), ("tsc", "--noEmit")),
        lint_preset_labels=(
            ("node", "Syntax checks (no type checking)"),
            ("tsc", "TypeScript · tsc --noEmit"),
        ),
        preset_summary="node --test; node --check or tsc --noEmit. Native TypeScript supports erasable types, not JSX/TSX, path aliases or framework test runners.",
        default_task_contract="node-feature-v1",
        repair_prompt_key="repair_node",
        append_guidance_to_repair=True,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message="Node acceptance tests are immutable; correct the ticket in a newly reviewed run",
        test_collection_mode="path",
        suppression_pattern=_COMMON_SUPPRESSION_RE,
        symbol_pattern=_JS_TS_SYMBOL_RE,
        resource_profile=ResourceProfile(),
    ),
    DOTNET: StackAdapter(
        id=DOTNET,
        display_name=".NET 8/9 · xUnit",
        image_env_var="LIVE_DOTNET_SANDBOX_IMAGE",
        source_suffixes=frozenset({".cs"}),
        normalizable_suffixes=frozenset({".cs"}),
        manifests=frozenset(
            {
                "Directory.Build.props",
                "Directory.Build.targets",
                "Directory.Packages.props",
                "global.json",
                "NuGet.Config",
                "nuget.config",
                "packages.lock.json",
            }
        ),
        manifest_suffixes=(".csproj", ".sln"),
        protected_paths=(
            "*.sln",
            "**/*.sln",
            "*.csproj",
            "**/*.csproj",
            "Directory.Build.*",
            "**/Directory.Build.*",
            "Directory.Packages.props",
            "**/Directory.Packages.props",
            "global.json",
            "**/global.json",
            "NuGet.Config",
            "**/NuGet.Config",
            "nuget.config",
            "**/nuget.config",
            "packages.lock.json",
            "**/packages.lock.json",
        ),
        default_allowed_paths=("src/**", "tests/**", "README.md", "docs/**"),
        default_test_command=("dotnet", "test", "--no-build"),
        valid_test_commands=(("dotnet", "test", "--no-build"),),
        default_lint_command=("dotnet", "build", "--no-restore"),
        valid_lint_commands=(
            ("dotnet", "build", "--no-restore"),
            ("dotnet", "format", "--verify-no-changes", "--no-restore"),
        ),
        lint_preset_labels=(
            ("dotnet-build", "dotnet build --no-restore"),
            ("dotnet-format", "dotnet format --verify-no-changes"),
        ),
        preset_summary="dotnet test --no-build; dotnet build --no-restore or dotnet format --verify-no-changes.",
        default_task_contract="dotnet-feature-v1",
        repair_prompt_key="repair_node",
        append_guidance_to_repair=True,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message=".NET acceptance tests are immutable; correct the ticket in a newly reviewed run",
        guidance_summary=(
            ".NET 8/9 (C#): add NEW xUnit tests under tests/ or *Tests.cs; use interfaces/fakes for external brokers like RabbitMQ. "
            "Never modify .csproj, .sln, Directory.*, or lockfiles; never invoke restore/network/shell commands or skip tests."
        ),
        test_collection_mode="stem",
        suppression_pattern=_DOTNET_SUPPRESSION_RE,
        symbol_pattern=_CSHARP_SYMBOL_RE,
        resource_profile=_COMPILED_RESOURCE_PROFILE,
    ),
    JAVA_MAVEN: StackAdapter(
        id=JAVA_MAVEN,
        display_name="Java 21 · Maven + JUnit 5",
        image_env_var="LIVE_JAVA_SANDBOX_IMAGE",
        source_suffixes=frozenset({".java"}),
        normalizable_suffixes=frozenset({".java"}),
        manifests=frozenset({"pom.xml"}),
        manifest_suffixes=("/pom.xml",),
        protected_paths=(
            "pom.xml",
            "**/pom.xml",
            ".mvn/**",
            "**/.mvn/**",
            "mvnw",
            "mvnw.cmd",
            "**/mvnw*",
            "checkstyle*.xml",
            "**/checkstyle*.xml",
        ),
        default_allowed_paths=("src/main/java/**", "src/test/java/**", "README.md", "docs/**"),
        default_test_command=("mvn", "-B", "-o", "test"),
        valid_test_commands=(("mvn", "-B", "-o", "test"),),
        default_lint_command=("mvn", "-B", "-o", "test-compile"),
        valid_lint_commands=(
            ("mvn", "-B", "-o", "test-compile"),
            ("mvn", "-B", "-o", "checkstyle:check"),
        ),
        lint_preset_labels=(
            ("mvn-compile", "mvn -o test-compile"),
            ("mvn-checkstyle", "mvn -o checkstyle:check"),
        ),
        preset_summary="mvn -B -o test; mvn -B -o test-compile or checkstyle:check (offline /opt/m2 cache).",
        default_task_contract="java-feature-v1",
        repair_prompt_key="repair_node",
        append_guidance_to_repair=True,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message="Java acceptance tests are immutable; correct the ticket in a newly reviewed run",
        guidance_summary=(
            "Java 21 (Maven + JUnit 5): add NEW *Test.java files under src/test/java/; mock external brokers (RabbitMQ/DB) cleanly. "
            "Never modify pom.xml, .mvn/, mvnw, or checkstyle configs; never suppress warnings or mark tests @Disabled."
        ),
        test_collection_mode="stem",
        suppression_pattern=_JAVA_SUPPRESSION_RE,
        symbol_pattern=_JAVA_SYMBOL_RE,
        resource_profile=_COMPILED_RESOURCE_PROFILE,
    ),
    ANGULAR: StackAdapter(
        id=ANGULAR,
        display_name="Angular · ngc + Vitest/Jest",
        image_env_var="LIVE_ANGULAR_SANDBOX_IMAGE",
        source_suffixes=frozenset({".ts", ".html", ".scss", ".css"}),
        normalizable_suffixes=frozenset({".ts", ".html", ".scss", ".css"}),
        manifests=frozenset(
            {
                "angular.json",
                "package.json",
                "package-lock.json",
                "pnpm-lock.yaml",
                "yarn.lock",
                "tsconfig.json",
            }
        ),
        manifest_suffixes=(
            "tsconfig.app.json",
            "tsconfig.spec.json",
            "vitest.config.ts",
            "vitest.config.mts",
            "jest.config.ts",
            "jest.config.js",
        ),
        protected_paths=(
            "angular.json",
            "**/angular.json",
            "vitest.config.*",
            "**/vitest.config.*",
            "jest.config.*",
            "**/jest.config.*",
            "karma.conf.*",
            "**/karma.conf.*",
        ),
        default_allowed_paths=("src/**", "README.md", "docs/**"),
        default_test_command=("vitest", "run"),
        valid_test_commands=(("vitest", "run"), ("jest", "--ci")),
        default_lint_command=("ngc", "--noEmit"),
        valid_lint_commands=(
            ("ngc", "--noEmit"),
            ("ng", "build", "--configuration=development"),
        ),
        lint_preset_labels=(
            ("ngc", "Angular · ngc --noEmit"),
            ("ng-build", "Angular · ng build (development)"),
        ),
        preset_summary="vitest run or jest --ci; ngc --noEmit or ng build --configuration=development.",
        default_task_contract="angular-feature-v1",
        repair_prompt_key="repair_node",
        append_guidance_to_repair=True,
        include_python_state_guidance=False,
        allow_test_repair=False,
        test_repair_disabled_message="Angular acceptance tests are immutable; correct the ticket in a newly reviewed run",
        guidance_summary=(
            "Angular (TypeScript + Vitest/Jest): add NEW *.spec.ts or *.test.ts files under src/. "
            "Never modify angular.json, package.json, tsconfig*, vitest/jest configs; never skip tests or disable TypeScript checks."
        ),
        test_collection_mode="path",
        suppression_pattern=_ANGULAR_SUPPRESSION_RE,
        symbol_pattern=_JS_TS_SYMBOL_RE,
        resource_profile=_COMPILED_RESOURCE_PROFILE,
    ),
}

# Backward-compatible views for existing callers and tests.
SOURCE_SUFFIXES: dict[str, set[str]] = {
    stack_id: set(spec.source_suffixes) for stack_id, spec in STACK_REGISTRY.items()
}
MANIFESTS: dict[str, set[str]] = {stack_id: set(spec.manifests) for stack_id, spec in STACK_REGISTRY.items()}


def get_adapter(stack_id: str) -> StackAdapter:
    """Look up a registered ``StackAdapter`` by ID or raise ``ValueError``."""
    if stack_id not in STACK_REGISTRY:
        raise ValueError("Unsupported execution adapter")
    return STACK_REGISTRY[stack_id]


def list_adapters() -> list[StackAdapter]:
    """Return all registered execution stack adapters in display order."""
    return list(STACK_REGISTRY.values())


def adapter(profile: dict) -> str:
    """Resolve and validate the execution stack ID from a profile dictionary."""
    value = profile.get("stack_adapter", PYTHON)
    get_adapter(value)
    return value


def is_test(path: str, stack: str = PYTHON, workspace_root: str = "") -> bool:
    """Return True if *path* is a test file for *stack*."""
    return get_adapter(stack).is_test(path, workspace_root)


def commands(stack: str, test: list[str], lint: list[str]) -> None:
    """Validate structured test/lint command presets for *stack*."""
    get_adapter(stack).validate_commands(test, lint)


def layout(files: dict[str, str], stack: str) -> None:
    """Validate repository baseline file layout for *stack*."""
    get_adapter(stack).check_layout(files)


def guidance(profile: dict) -> str:
    """Return execution-stack prompt guidance for the profile's stack."""
    return get_adapter(adapter(profile)).format_guidance(profile)


def all_indexable_suffixes() -> frozenset[str]:
    """Return all code and documentation suffixes indexed by context retrieval."""
    suffixes: set[str] = {".md", ".rst", ".txt"}
    for spec in STACK_REGISTRY.values():
        suffixes.update(spec.source_suffixes)
    return frozenset(suffixes)


def extract_lexical_symbols(path: str, lines: list[str]) -> list[tuple[str, int, str]]:
    """Extract regex-matched symbol summaries for stacks using lexical symbol extraction."""
    suffix = PurePosixPath(path).suffix
    patterns = [
        spec.symbol_pattern
        for spec in STACK_REGISTRY.values()
        if spec.symbol_pattern and suffix in spec.source_suffixes
    ]
    if not patterns:
        return []
    compiled = [re.compile(pattern) for pattern in dict.fromkeys(patterns)]
    extracted: list[tuple[str, int, str]] = []
    for line, text in enumerate(lines, 1):
        for pattern in compiled:
            match = pattern.match(text)
            if match:
                extracted.append((match[1], line, "\n".join(lines[line - 1 : line + 19])[:12000]))
                break
    return extracted


def public_catalog(stack_runtimes: dict[str, str] | None = None) -> list[dict]:
    """Return public adapter descriptors paired with optional runtime health statuses."""
    statuses = stack_runtimes or {}
    return [
        spec.to_public_dict(statuses.get(spec.id, "ok" if spec.id == PYTHON else "not_configured"))
        for spec in STACK_REGISTRY.values()
    ]
