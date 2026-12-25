"""Offline unit tests for ScienceExtreme scientific & packaging metadata.

Validates:
- Core open-science and community files exist and are non-empty (LICENSE,
  README.md, CITATION.cff, CONTRIBUTING.md, CODE_OF_CONDUCT.md, pyproject.toml).
- CITATION.cff follows CFF 1.2.0 required fields, valid ORCID, Zenodo DOI,
  ISO release date, and MIT license.
- pyproject.toml conforms to PEP 621 packaging metadata, valid PEP 440 version,
  optional dependency groups, URLs, and entry points.
- Cross-file consistency between CITATION.cff, pyproject.toml, and LICENSE
  (repository URL, license, author, and release/dev version ordering).

Designed to run offline on Python 3.10+ using only the Python standard library
and pytest (falls back gracefully when tomllib/PyYAML are unavailable).
"""

from __future__ import annotations

import ast
import datetime
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_COMMUNITY_FILES = (
    "CITATION.cff",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
    "pyproject.toml",
)

PEP440_RE = re.compile(
    r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?P<pre>(?:a|b|rc)\d+|\.dev\d+|\.post\d+)?$"
)
SEMVER_RE = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
ORCID_RE = re.compile(r"^https://orcid\.org/\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
ZENODO_DOI_RE = re.compile(r"^10\.5281/zenodo\.\d+$")
ZENODO_URL_RE = re.compile(r"^https://doi\.org/10\.5281/zenodo\.\d+$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------------------
# Lightweight stdlib loaders (Python 3.10+ compatible, zero extra deps)
# ---------------------------------------------------------------------------


def _strip_toml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def _split_top_level(text: str, sep: str = ",") -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    depth_brack = 0
    depth_brace = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif not in_single and not in_double:
            if ch == "[":
                depth_brack += 1
            elif ch == "]":
                depth_brack -= 1
            elif ch == "{":
                depth_brace += 1
            elif ch == "}":
                depth_brace -= 1
            elif ch == sep and depth_brack == 0 and depth_brace == 0:
                parts.append("".join(buf).strip())
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_toml_value(val: str) -> Any:
    val = val.strip()
    if val == "true":
        return True
    if val == "false":
        return False
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return ast.literal_eval(val)
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(item) for item in _split_top_level(inner) if item]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        obj: Dict[str, Any] = {}
        if inner:
            for pair in _split_top_level(inner):
                k, v = pair.split("=", 1)
                obj[k.strip().strip('"').strip("'")] = _parse_toml_value(v)
        return obj
    try:
        return int(val)
    except ValueError:
        try:
            return float(val)
        except ValueError:
            return val


def _parse_simple_toml(raw: str) -> Dict[str, Any]:
    """Minimal TOML parser for Python 3.10 fallback when tomllib/tomli is absent."""
    data: Dict[str, Any] = {}
    current = data
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = _strip_toml_comment(lines[i]).strip()
        i += 1
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            section_parts = [p.strip().strip('"').strip("'") for p in line[1:-1].split(".")]
            target = data
            for part in section_parts:
                target = target.setdefault(part, {})
            current = target
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip().strip('"').strip("'")
            val = val.strip()
            # Join multiline arrays
            while val.count("[") > val.count("]") and i < len(lines):
                val += " " + _strip_toml_comment(lines[i]).strip()
                i += 1
            current[key] = _parse_toml_value(val)
    return data


def _load_toml(path: Path) -> Dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    try:
        import tomllib  # type: ignore[import-not-found]

        return tomllib.loads(raw)
    except ModuleNotFoundError:
        try:
            import tomli  # type: ignore[import-not-found]

            return tomli.loads(raw)
        except ModuleNotFoundError:
            return _parse_simple_toml(raw)


def _unquote_yaml_scalar(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
        return val[1:-1]
    return val


def _parse_simple_cff(raw: str) -> Dict[str, Any]:
    """Minimal YAML subset parser for CITATION.cff when PyYAML is absent."""
    data: Dict[str, Any] = {}
    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if not line.startswith(" ") and ":" in line:
            key, rest = line.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            i += 1
            if rest in {">-", ">", "|-", "|"}:
                block: List[str] = []
                while i < len(lines) and (lines[i].startswith("  ") or not lines[i].strip()):
                    block.append(lines[i].strip())
                    i += 1
                data[key] = " ".join(part for part in block if part).strip()
            elif rest == "":
                items: List[Any] = []
                while i < len(lines) and (lines[i].startswith("  ") or not lines[i].strip()):
                    sub = lines[i].strip()
                    i += 1
                    if not sub or sub.startswith("#"):
                        continue
                    if sub.startswith("- "):
                        entry_str = sub[2:].strip()
                        if ":" in entry_str:
                            ek, ev = entry_str.split(":", 1)
                            item_dict: Dict[str, str] = {ek.strip(): _unquote_yaml_scalar(ev)}
                            while i < len(lines) and lines[i].startswith("    "):
                                nested = lines[i].strip()
                                i += 1
                                if ":" in nested:
                                    nk, nv = nested.split(":", 1)
                                    item_dict[nk.strip()] = _unquote_yaml_scalar(nv)
                            items.append(item_dict)
                        else:
                            items.append(_unquote_yaml_scalar(entry_str))
                data[key] = items
            else:
                data[key] = _unquote_yaml_scalar(rest)
        else:
            i += 1
    return data


def _load_cff(path: Path) -> Dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-not-found]

        loaded = yaml.safe_load(raw)
        assert isinstance(loaded, dict), "CITATION.cff root must be a YAML mapping"
        return loaded
    except ModuleNotFoundError:
        return _parse_simple_cff(raw)


def _version_tuple(version_str: str) -> Tuple[int, int, int]:
    match = PEP440_RE.match(version_str)
    assert match is not None, f"Invalid version format: {version_str!r}"
    return int(match.group("major")), int(match.group("minor")), int(match.group("patch"))


# ---------------------------------------------------------------------------
# 1. Core open-science & community files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rel_path", REQUIRED_COMMUNITY_FILES)
def test_required_community_files_exist_and_non_empty(rel_path: str) -> None:
    path = ROOT / rel_path
    assert path.is_file(), f"Required community/metadata file missing: {rel_path}"
    content = path.read_text(encoding="utf-8").strip()
    assert len(content) > 0, f"Required community/metadata file is empty: {rel_path}"


def test_license_file_is_mit() -> None:
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Permission is hereby granted, free of charge" in license_text


# ---------------------------------------------------------------------------
# 2. CITATION.cff validation
# ---------------------------------------------------------------------------


def test_citation_cff_required_fields_and_identifiers() -> None:
    cff = _load_cff(ROOT / "CITATION.cff")

    assert str(cff.get("cff-version")) == "1.2.0"
    assert cff.get("type") == "software"
    assert isinstance(cff.get("message"), str) and cff["message"].strip()
    assert isinstance(cff.get("title"), str) and "ScienceExtreme" in cff["title"]
    assert cff.get("license") == "MIT"

    version = str(cff.get("version", ""))
    assert SEMVER_RE.match(version), f"CITATION.cff version must be SemVer X.Y.Z, got {version!r}"

    date_val = cff.get("date-released")
    if isinstance(date_val, datetime.date):
        date_str = date_val.isoformat()
    else:
        date_str = str(date_val or "")
    assert ISO_DATE_RE.match(date_str), f"Invalid date-released in CITATION.cff: {date_str!r}"
    datetime.date.fromisoformat(date_str)

    doi = str(cff.get("doi", ""))
    assert ZENODO_DOI_RE.match(doi), f"Invalid Zenodo DOI in CITATION.cff: {doi!r}"
    assert cff.get("url") == f"https://doi.org/{doi}"

    repo_url = str(cff.get("repository-code", ""))
    assert repo_url.startswith("https://github.com/"), f"Unexpected repository-code: {repo_url!r}"

    authors = cff.get("authors")
    assert isinstance(authors, list) and len(authors) >= 1
    first_author = authors[0]
    assert isinstance(first_author.get("family-names"), str) and first_author["family-names"].strip()
    assert isinstance(first_author.get("given-names"), str) and first_author["given-names"].strip()
    orcid = str(first_author.get("orcid", ""))
    assert ORCID_RE.match(orcid), f"Invalid ORCID URL in CITATION.cff: {orcid!r}"

    keywords = cff.get("keywords")
    assert isinstance(keywords, list) and len(keywords) >= 3
    assert all(isinstance(k, str) and k.strip() for k in keywords)

    abstract = cff.get("abstract")
    assert isinstance(abstract, str) and len(abstract.strip()) >= 50


# ---------------------------------------------------------------------------
# 3. pyproject.toml validation
# ---------------------------------------------------------------------------


def test_pyproject_toml_packaging_metadata() -> None:
    pyproject = _load_toml(ROOT / "pyproject.toml")

    build_sys = pyproject.get("build-system", {})
    assert isinstance(build_sys.get("requires"), list) and len(build_sys["requires"]) > 0
    assert isinstance(build_sys.get("build-backend"), str) and build_sys["build-backend"].strip()

    project = pyproject.get("project", {})
    assert project.get("name") == "scienceextreme"

    version = str(project.get("version", ""))
    assert PEP440_RE.match(version), f"Invalid PEP 440 version in pyproject.toml: {version!r}"

    assert isinstance(project.get("description"), str) and len(project["description"].strip()) >= 15
    assert project.get("license") == "MIT"

    readme_rel = project.get("readme")
    assert isinstance(readme_rel, str) and (ROOT / readme_rel).is_file()

    license_files = project.get("license-files", [])
    assert isinstance(license_files, list) and len(license_files) >= 1
    for lf in license_files:
        assert (ROOT / lf).is_file(), f"Missing license file declared in pyproject.toml: {lf}"

    req_py = str(project.get("requires-python", ""))
    assert req_py.startswith(">=3."), f"Unexpected requires-python: {req_py!r}"

    authors = project.get("authors", [])
    assert isinstance(authors, list) and len(authors) >= 1
    assert isinstance(authors[0].get("name"), str) and authors[0]["name"].strip()
    assert "@" in str(authors[0].get("email", ""))

    deps = project.get("dependencies", [])
    assert isinstance(deps, list) and len(deps) >= 1

    opt_deps = project.get("optional-dependencies", {})
    for group in ("gui", "browser", "all", "dev"):
        assert group in opt_deps and isinstance(opt_deps[group], list) and len(opt_deps[group]) >= 1

    urls = project.get("urls", {})
    for key in ("Homepage", "Documentation", "Repository", "Issues", "DOI"):
        val = str(urls.get(key, ""))
        assert val.startswith("https://"), f"Missing or non-HTTPS URL for project.urls.{key}: {val!r}"
    assert ZENODO_URL_RE.match(str(urls["DOI"])), f"Invalid Zenodo DOI URL in pyproject.toml: {urls['DOI']!r}"

    scripts = project.get("scripts", {})
    assert "scienceextreme" in scripts
    assert "scienceextreme-gui" in scripts


# ---------------------------------------------------------------------------
# 4. Cross-file consistency checks
# ---------------------------------------------------------------------------


def test_cross_file_metadata_consistency() -> None:
    cff = _load_cff(ROOT / "CITATION.cff")
    pyproject = _load_toml(ROOT / "pyproject.toml")
    project = pyproject["project"]
    urls = project["urls"]

    # License matches across CITATION.cff and pyproject.toml
    assert cff["license"] == project["license"]

    # Repository URL matches across CITATION.cff and pyproject.toml
    assert cff["repository-code"] == urls["Repository"] == urls["Homepage"]

    # Primary author family name matches across CITATION.cff and pyproject.toml
    cff_family = cff["authors"][0]["family-names"]
    pyproject_author_names = " ".join(a.get("name", "") for a in project["authors"])
    assert cff_family in pyproject_author_names

    # Version ordering: pyproject.toml base version >= CITATION.cff released version;
    # when pyproject.toml is a final release (not .dev/a/b/rc), versions must match exactly.
    py_ver = str(project["version"])
    cff_ver = str(cff["version"])
    py_match = PEP440_RE.match(py_ver)
    assert py_match is not None
    assert _version_tuple(py_ver) >= _version_tuple(cff_ver), (
        f"pyproject.toml version ({py_ver}) is behind CITATION.cff version ({cff_ver})"
    )
    if py_match.group("pre") is None:
        assert py_ver == cff_ver, (
            f"Final release version mismatch: pyproject.toml={py_ver!r} vs CITATION.cff={cff_ver!r}"
        )


def test_main_entrypoint_is_valid_python() -> None:
    main_path = ROOT / "main.py"
    assert main_path.is_file()
    source = main_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename="main.py")
    assert tree is not None
