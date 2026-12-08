import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
CORE_PATHS = ROOT / "docs/benchmark-v3/CORE-PATHS.txt"
DOMAIN_WORD = re.compile(
    r"(?<![A-Za-z0-9])(?:alert|sar|kyc|kyb|aml|custodian|ugma|structuring|"
    r"cve|patch|campaign|creative)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
EXCLUDED = {"fixtures", "data", "domain-packs", "domain_packs", "plugins", "tests"}
SOURCE_EXTENSIONS = {".py", ".sql", ".js", ".jsx", ".ts", ".tsx"}


def core_sources(directory):
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix not in SOURCE_EXTENSIONS:
            continue
        if EXCLUDED.intersection(path.relative_to(ROOT).parts):
            continue
        assert path.resolve().is_relative_to(ROOT), f"Core source escapes the repository: {path}"
        yield path


def domain_lines(content):
    for number, line in enumerate(content.splitlines(), 1):
        for word in DOMAIN_WORD.finditer(line):
            yield number, word.group()


def test_req_g3_core_source_is_domain_neutral():
    directories = [
        item
        for line in CORE_PATHS.read_text().splitlines()
        if (item := line.split("#", 1)[0].strip())
    ]
    assert directories and len(directories) == len(set(directories)), "List each core path once"
    violations = []
    for item in directories:
        directory = (ROOT / item).resolve()
        assert directory.is_relative_to(ROOT) and directory.is_dir(), f"Invalid core path: {item}"
        files = list(core_sources(directory))
        assert files, f"No eligible core source under {item}"
        for path in files:
            for number, word in domain_lines(path.read_text()):
                violations.append(f"{path.relative_to(ROOT)}:{number}: {word}")
    assert not violations, "\n".join(violations)


def test_req_g3_reports_case_insensitive_words_at_exact_lines():
    assert list(domain_lines("dispatch neutral\nAML_rule\nPATCHWORK\nget-Cve")) == [
        (2, "AML"),
        (4, "Cve"),
    ]
