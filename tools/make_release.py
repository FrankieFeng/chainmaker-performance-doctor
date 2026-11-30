#!/usr/bin/env python3
"""Stage, audit and archive the explicit final submission payload."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_NAME = "chainmaker-performance-doctor-final"
SKILL = "skills/chainmaker-performance-doctor"
WASM = {
    "data/compute-go.wasm": "d6e8dce74dd17cfddaea3f74ca4c4eff7b3e7937c7849eecf094bee02da77ccc",
    "data/compute-go-cvw.wasm": "e8b1fe3648b9f731f90352aff1796195f9f1efd1c4043bafec966fac53952507",
    "data/fact-go.wasm": "02d64cbced7c34b02b0d90ba78668458bdfc97d0db6068750d81077357b28dcd",
}
ANALYSIS_FILES = ("profile.json", "opcode_distribution.json", "function_inventory.json",
                  "wasm_size_report.json", "summary.md")
FILES = (
    ".gitignore", "README.md", "cm_profiler.py", "doctor.py", "harness/lifecycle_harness.py",
    "docs/DEMO.md", "docs/SUBMISSION.md", "tools/make_release.py",
    "doctor_demo/capture.py", "doctor_demo/live.py", "doctor_demo/report.py",
    *(f"doctor_demo/assets/{name}" for name in (
        "ECHARTS-LICENSE", "ECHARTS-NOTICE", "echarts.min.js", "report.css", "report.html", "report.js")),
    *(f"tests/{name}" for name in ("test_cm_profiler.py", "test_doctor_demo.py", "test_doctor_rules.py")),
    *(f"{SKILL}/{name}" for name in (
        "SKILL.md", "rules/bottlenecks.yaml", "references/chainmaker_metrics.md",
        "references/wasm_diagnostics.md", "scripts/analyze.py", "scripts/diagnose.py", "scripts/check_logs.py")),
    "demos/README.md", "demos/scenario_a/run.py", "demos/scenario_a/expected_result.json",
    "demos/scenario_b/run.py", "demos/scenario_b/expected_result.json",
    "demos/scenario_b/config/chainmaker.yml", "demos/scenario_b/generate_simulated_logs.py",
    *(f"demos/scenario_b/logs/system.log.{i}" for i in range(1, 5)),
    *(f"reports/phase3/demo_a/{name}" for name in ("analysis.json", "diagnosis.json", "report.md")),
    *(f"reports/phase3/demo_a/raw_analysis/{name}" for name in (*ANALYSIS_FILES, "timeline.json")),
    "reports/phase3/demo_b/diagnosis.json", "reports/phase3/demo_b/report.md",
    "reports/phase3.2/unknown_contract_combined/diagnosis.json",
    "reports/phase3.2/unknown_contract_combined/report.md",
    "reports/phase3.2/unknown_contract/analysis.json",
    *(f"reports/phase3.2/unknown_contract/raw_analysis/{name}" for name in ANALYSIS_FILES),
    *WASM,
)
# Match native paths as well as JSON-escaped Windows separators.
USER_PATH = re.compile(r"(?i)(?:[a-z]:[\\/]+users[\\/]+|(?:/mnt/[a-z])?/users/|/home/)[\w. -]+(?=[\\/])")
REPO_PATH = re.compile(USER_PATH.pattern + r"""[^\n'"<>]*?[\\/]+cm-profiler-poc(?=[\\/])""")
CVW_PATH = re.compile(USER_PATH.pattern + r"""[^\n'"<>]*?[\\/]+strategy-1(?=[\\/]+network[\\/]+node\d)""")
SENSITIVE = {
    "PEM credential": re.compile(rb"-----BEGIN (?:[A-Z0-9 ]*PRIVATE KEY|CERTIFICATE|PGP PRIVATE KEY BLOCK)-----"),
    "access token": re.compile(rb"\b(?:gh[pousr]_[0-9A-Za-z]{25,}|github_pat_[0-9A-Za-z_]{35,}|sk-(?:proj-)?[0-9A-Za-z_-]{20,}|xox[baprs]-[0-9A-Za-z-]{15,}|AKIA[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35})\b"),
    "SSH credential": re.compile(rb"\bopenssh-key-v1\x00"),
    "credential assignment": re.compile(
        rb"""(?im)^\s*["']?(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret)["']?\s*[:=]\s*['"][^'"\s]{8,}['"]"""),
}
HTML = "reports/demo-html/report.html"


def sha256(blob):
    return hashlib.sha256(blob).hexdigest()


def audit(name, blob):
    for check, pattern in SENSITIVE.items():
        if pattern.search(blob):
            raise ValueError(f"{name}: potential {check}")
    if name not in WASM and USER_PATH.search(blob.decode("utf-8")):
        raise ValueError(f"{name}: unredacted user directory")


def stage(root, folder):
    for name in FILES:
        source = root / name
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Expected regular file inside the source tree: {name}")
        blob = source.read_bytes()
        if name in WASM:
            if sha256(blob) != WASM[name]:
                raise ValueError(f"{name}: WASM differs from the reviewed sample")
        else:
            body = blob.decode("utf-8")
            body = CVW_PATH.sub("<CVW_RUN>/strategy-1", body)
            body = REPO_PATH.sub("<POC_ROOT>", body)
            blob = USER_PATH.sub("<LOCAL_HOME>", body).encode("utf-8")
        audit(name, blob)
        destination = folder / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(blob)
    subprocess.run([sys.executable, "-B", "doctor.py", "offline",
                    "--input", "reports/phase3.2/unknown_contract_combined",
                    "--reference", "reports/phase3/demo_a",
                    "--reference", "reports/phase3/demo_b", "--output", HTML],
                   cwd=folder, check=True, stdout=subprocess.DEVNULL)
    audit(HTML, (folder / HTML).read_bytes())


def build(root, out, name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name):
        raise ValueError("Invalid release name")
    out.mkdir(parents=True, exist_ok=True)
    directory = out / name
    archive = out / f"{name}.zip"
    checksum = out / f"{name}.zip.sha256"
    if any(p.exists() or p.is_symlink() for p in (directory, archive, checksum)):
        raise FileExistsError("Release output already exists; choose a new --name or --out")
    with tempfile.TemporaryDirectory(prefix=".release-", dir=out) as temporary:
        work = Path(temporary)
        staged = work / name
        stage(root, staged)
        payload = sorted((*FILES, HTML))
        manifest = "RELEASE-MANIFEST.sha256"
        (staged / manifest).write_text(
            "".join(f"{sha256((staged / f).read_bytes())}  {f}\n" for f in payload), encoding="utf-8")
        members = [*payload, manifest]
        temporary_zip = work / archive.name
        with zipfile.ZipFile(temporary_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zip_file:
            for name_in_zip in members:
                entry = zipfile.ZipInfo(name_in_zip)
                entry.compress_type = zipfile.ZIP_DEFLATED
                zip_file.writestr(entry, (staged / name_in_zip).read_bytes())
        with zipfile.ZipFile(temporary_zip) as zip_file:
            if zip_file.namelist() != members or zip_file.testzip():
                raise ValueError("ZIP failed integrity or member audit")
        temp_checksum = work / checksum.name
        temp_checksum.write_text(f"{sha256(temporary_zip.read_bytes())}  {archive.name}\n", encoding="utf-8")
        staged.rename(directory)
        temporary_zip.rename(archive)
        temp_checksum.rename(checksum)
    print(f"{directory}\n{archive}\n{checksum}\n{len(members)} files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--name", default=DEFAULT_NAME)
    args = parser.parse_args()
    try:
        build(args.root.resolve(), args.out.resolve(), args.name)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"release: {exc}\n")


if __name__ == "__main__":
    main()
