"""Distribution and compatibility guards for the release.

- The flat CLI (sieve-referee) keeps its outputs byte-identical: the
  reference files under tests/reference_outputs/v1_6_0/ were captured
  from the published 1.6.0 distribution (PyPI wheel, fresh virtualenv)
  on the repository's own testdocs and on a fixed audit sample; this
  release must reproduce them byte for byte.  The CLI pins its stdout
  and its generated report files to LF line endings and prints report
  paths with forward slashes, so these comparisons hold on every host;
  Windows runners check the tree out with core.autocrlf=true, so the
  expected side is folded back to LF while the produced side is
  compared raw.
- The wheel carries the new entry point: built into a fresh folder and
  installed into a fresh virtualenv, the ``sieve-referee-diff`` command
  runs and exits with the documented codes.
- The copyright line sits in README.md and LICENSE.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv as venv_module
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

REFERENCES = REPO_ROOT / "tests" / "reference_outputs" / "v1_6_0"

# the fixed audit sample the reference outputs were captured from
AUDIT_TEXT = ("この手法はすべての入力に対して正しい結果を返す。"
              "サンプルでは 3 件を確認した。\n"
              "確実に誰でも使える。ただし特定の環境では失敗する。\n")
AUDIT_BACKING = "theorem"


def _run_cli(args, cwd):
    return subprocess.run(
        [sys.executable, "-m", "sieve_referee.cli"] + args,
        capture_output=True, cwd=str(cwd))


def _reference_bytes(name):
    """Reference bytes with checkout-induced CRLF folded back to LF.

    Windows runners check the tree out with core.autocrlf=true, so the
    LF-only reference files land on disk as CRLF.  That rewrite is git's
    checkout artifact, not a property of the 1.6.0 distribution, whose
    bytes are LF-only like the CLI output side this release pins.  The
    produced side is compared raw, so a CRLF regression in the CLI would
    still fail the byte identity.
    """
    return (REFERENCES / name).read_bytes().replace(b"\r\n", b"\n")


class TestExistingCliByteIdentity(unittest.TestCase):
    """既存の平らな CLI の出力は 1.6.0 とバイト一致する(代表の入力で試験)。"""

    def test_pair_lane_json_matches_the_1_6_0_distribution(self):
        expected = _reference_bytes("cli_json.json")
        try:
            proc = _run_cli(["./testdocs", "--json"], REPO_ROOT)
        finally:
            shutil.rmtree(REPO_ROOT / "reports", ignore_errors=True)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, expected)

    def test_standalone_report_matches_the_1_6_0_distribution(self):
        expected = _reference_bytes("cli_standalone.html")
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "reports"
            proc = _run_cli(["./testdocs", "--standalone",
                             "--output-dir", str(out_dir)], REPO_ROOT)
            self.assertEqual(proc.returncode, 0)
            produced = (out_dir / "sieve_dashboard_standalone.html")
            self.assertEqual(produced.read_bytes(), expected)

    def test_audit_lane_matches_the_1_6_0_distribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            docs = work / "audit_docs"
            docs.mkdir()
            # write_bytes: 監査サンプルの改行をどの OS でも LF に固定する。
            # write_text は Windows で CRLF を書き、char_count が参照とずれる。
            (docs / "claim.txt").write_bytes(AUDIT_TEXT.encode("utf-8"))
            sentence = AUDIT_TEXT.split("。")[0] + "。"
            tags = {hashlib.sha256(
                sentence.strip().encode("utf-8")).hexdigest(): AUDIT_BACKING}
            tags_path = docs / "tags.json"
            tags_path.write_text(json.dumps(tags, ensure_ascii=False,
                                            indent=2), encoding="utf-8")
            try:
                proc = _run_cli([str(docs), "--audit", "--audit-tags",
                                 str(tags_path), "--json"], REPO_ROOT)
            finally:
                shutil.rmtree(REPO_ROOT / "reports", ignore_errors=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout,
                             _reference_bytes("audit_json.json"))
            try:
                proc = _run_cli([str(docs), "--audit", "--audit-tags",
                                 str(tags_path)], REPO_ROOT)
            finally:
                shutil.rmtree(REPO_ROOT / "reports", ignore_errors=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout,
                             _reference_bytes("audit_human.txt"))


class TestWheelCarriesTheDiffEntryPoint(unittest.TestCase):

    def test_wheel_installs_and_runs_the_diff_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            dist = tmp / "dist"
            build = subprocess.run(
                [sys.executable, "-m", "pip", "wheel", "--no-deps",
                 "--no-build-isolation", "-w", str(dist), str(REPO_ROOT)],
                capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            wheels = list(dist.glob("sieve_referee-*.whl"))
            self.assertEqual(len(wheels), 1)
            venv_dir = tmp / "venv"
            venv_module.create(str(venv_dir), with_pip=True)
            py = venv_dir / ("bin/python" if sys.platform != "win32"
                             else "Scripts/python.exe")
            install = subprocess.run(
                [str(py), "-m", "pip", "install", "--no-deps",
                 str(wheels[0])],
                capture_output=True, text=True,
                env=dict(os.environ, PYTHONPATH=""))
            self.assertEqual(install.returncode, 0,
                             install.stdout + install.stderr)
            # the wheel entry point exists and diffs two UTF-8 texts
            sample = tmp / "samples"
            sample.mkdir()
            old_f = sample / "old.txt"
            new_f = sample / "new.txt"
            old_f.write_text("結果は良好です。数値は30%です。", encoding="utf-8")
            new_f.write_text("結果は良好です。数値は50%です。", encoding="utf-8")
            diff_cmd = venv_dir / (
                "bin/sieve-referee-diff" if sys.platform != "win32"
                else "Scripts/sieve-referee-diff.exe")
            self.assertTrue(diff_cmd.exists(), str(diff_cmd))
            run = subprocess.run([str(diff_cmd), str(old_f), str(new_f),
                                  "--lang", "ja"],
                                 capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("REPLACED", run.stdout.decode("utf-8"))
            # usage errors keep the documented exit code
            run = subprocess.run(
                [str(diff_cmd), str(sample / "missing.txt"), str(new_f)],
                capture_output=True)
            self.assertEqual(run.returncode, 2)
            # the module entry runs as well
            run = subprocess.run(
                [str(py), "-m", "sieve_referee.diff_cli",
                 str(old_f), str(old_f), "--lang", "ja"],
                capture_output=True)
            self.assertEqual(run.returncode, 0)
            self.assertIn("queue: 0 item(s)",
                          run.stdout.decode("utf-8"))


class TestCopyrightNotice(unittest.TestCase):

    def test_readme_and_license_carry_the_copyright_line(self):
        line = "Copyright (c) 2026 Kai IWASAKI"
        license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn(line, license_text)
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(line, readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
