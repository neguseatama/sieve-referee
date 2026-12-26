"""Byte pins for the v1.8.0 release and the wheel test.

- The diff lane's existing outputs are byte-identical: the reference
  files under tests/reference_outputs/v1_7_0/ were captured from the
  published 1.7.0 distribution (PyPI wheel, fresh virtualenv).  stdout,
  the JSON report file and the review state reproduce byte for byte,
  with two enumerated release-driven exceptions: the JSON report's
  ``version`` value (1.7.0 -> 1.8.0) and the ``--help`` text (only the
  added argument lines differ).  Pip stdout on Windows writes CRLF and
  git may check the reference files out with CRLF, so both sides are
  folded to LF before comparing; the JSON report file is written by the
  CLI with the platform text mode, so it is folded the same way.
- The flat CLI (sieve-referee) output pins from 1.7.0: --json stdout,
  the standalone dashboard, the audit JSON and the audit human report.
- The wheel carries the document inputs and the HTML report: built into
  a fresh folder, installed into a fresh virtualenv and run with
  ``python -I`` from outside the repository tree.
"""
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv as venv_module
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_v1_8_0_docx_odt_html import (  # noqa: E402
    N_MD,
    O_MD,
    build_docx,
    _wp,
    _wr,
    sha_of,
)

REFERENCES = REPO_ROOT / "tests" / "reference_outputs" / "v1_7_0"

# the richer pair used for the --only / --order pin
OLD_RICH = ("本剤は成人の30%に効果があった（n=120、2025年調査）。"
            "副作用はない。ただし高齢者は対象外である。")
NEW_RICH = ("本剤は成人の50%に効果があった。副作用は必ずない。"
            "高齢者にも使える。2026年に追加調査を行った。")

# the fixed audit sample the flat CLI's audit references were captured from
AUDIT_TEXT = ("この手法はすべての入力に対して正しい結果を返す。"
              "サンプルでは 3 件を確認した。\n"
              "確実に誰でも使える。ただし特定の環境では失敗する。\n")
AUDIT_BACKING = "theorem"

# the lines --help is allowed to change (the two positional lines are
# replaced, the --html-file block is inserted)
OLD_POSITIONAL_LINES = [
    "  old                   旧の版(.txt か .md の UTF-8 テキスト、または"
    "ディレクトリ)",
    "  new                   新の版(.txt か .md の UTF-8 テキスト、または"
    "ディレクトリ)",
]
NEW_POSITIONAL_LINES = [
    "  old                   旧の版(.txt・.md のテキスト、.docx・.odt の"
    "文書、またはディレクトリ)",
    "  new                   新の版(.txt・.md のテキスト、.docx・.odt の"
    "文書、またはディレクトリ)",
]
HTML_OPTION_LINES = [
    "  --html-file HTML_FILE",
    "                        結果を自己完結の HTML 1",
    "                        ファイルで書き出す(外部の読み込みなし・"
    "スタイルはインライン・決定的)。出力先が既存のときは終了コード 2",
]


def _fold(data):
    return data.replace(b"\r\n", b"\n")


def _reference(name):
    return _fold((REFERENCES / name).read_bytes())


def _mask_version(data):
    return (data.replace(b'"version": "1.7.0"', b'"version": "-"')
                .replace(b'"version": "1.8.0"', b'"version": "-"'))


def _write_diff_fixtures(work):
    """The fixture files every diff-lane reference was captured from."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "o.md").write_bytes(O_MD.encode("utf-8"))
    (work / "n.md").write_bytes(N_MD.encode("utf-8"))
    (work / "rich_o.md").write_bytes(OLD_RICH.encode("utf-8"))
    (work / "rich_n.md").write_bytes(NEW_RICH.encode("utf-8"))
    (work / "c.docx").write_bytes(build_docx(
        _wp(_wr("地球は丸い。"))))
    review = {sha_of("新しい文。"): {"status": "checked",
                                     "note": "利用者の確認"}}
    (work / "review.json").write_text(
        json.dumps(review, ensure_ascii=False, indent=2),
        encoding="utf-8")
    audit = {sha_of("月は地球の衛星ではない。"): {
        "backing": "theorem", "scope": "universal"}}
    (work / "audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2),
        encoding="utf-8")
    old_dir = work / "old_dir"
    new_dir = work / "new_dir"
    old_dir.mkdir()
    new_dir.mkdir()
    (old_dir / "report.txt").write_bytes("最初の文。数値は30%です。\n"
                                         .encode("utf-8"))
    (old_dir / "notes.md").write_bytes("# 見出し\n本文です。\n"
                                       .encode("utf-8"))
    (new_dir / "report.txt").write_bytes("最初の文。数値は50%です。\n"
                                         .encode("utf-8"))
    (new_dir / "notes.md").write_bytes("# 見出し後\n本文です。\n"
                                       .encode("utf-8"))
    (new_dir / "fresh.txt").write_bytes("新しいファイルです。\n"
                                        .encode("utf-8"))
    return work


class _DiffCliCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.work = _write_diff_fixtures(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, args):
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
        return subprocess.run(
            [sys.executable, "-m", "sieve_referee.diff_cli"] + args,
            capture_output=True, cwd=str(self.work), env=env)


class TestDiffLaneMatchesThe170Distribution(_DiffCliCase):
    """版の比較の既存の出力は 1.7.0 の配布物とバイト一致する。"""

    maxDiff = None

    def test_pair_stdout_matches_the_170_distribution(self):  # RF-T39
        proc = self._run(["o.md", "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("diff_ja_pair.txt"))

    def test_en_stdout_matches_the_170_distribution(self):  # RF-T40
        proc = self._run(["o.md", "n.md", "--lang", "en"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("diff_ja_pair_en.txt"))

    def test_json_file_matches_modulo_the_version_value(self):  # RF-T41
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--json-file", "r.json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        produced = _mask_version(_fold(
            (self.work / "r.json").read_bytes()))
        expected = _mask_version(_reference("diff_ja_pair.json"))
        self.assertEqual(produced, expected)
        self.assertIn(b'"version": "1.8.0"', _fold(
            (self.work / "r.json").read_bytes()))
        self.assertIn(b'"version": "1.7.0"', _fold(
            (REFERENCES / "diff_ja_pair.json").read_bytes()))

    def test_density_only_stdout_matches_the_170_distribution(self):  # RF-T42
        proc = self._run(["rich_o.md", "rich_n.md", "--lang", "ja",
                          "--only", "NUMBER_CHANGED",
                          "--order", "density"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("diff_density_only.txt"))

    def test_directory_stdout_matches_the_170_distribution(self):  # RF-T43
        proc = self._run(["old_dir", "new_dir", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("diff_dir_pair.txt"))

    def test_review_and_audit_stdout_and_state_match_170(self):  # RF-T44
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--review", "review.json",
                          "--audit-tags", "audit.json",
                          "--review-out", "next.json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("diff_review_audit.txt"))
        self.assertEqual(
            _fold((self.work / "next.json").read_bytes()),
            _reference("diff_review_out.json"))

    def test_help_changes_only_by_the_added_lines(self):  # RF-T45
        env = dict(os.environ, COLUMNS="80")
        proc = subprocess.run(
            [sys.executable, "-m", "sieve_referee.diff_cli", "--help"],
            capture_output=True, cwd=str(REPO_ROOT), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        produced = proc.stdout.decode("utf-8").splitlines()
        reference = _reference("help_diff.txt").decode("utf-8").splitlines()

        def split_help(lines):
            blank = lines.index("")
            body = next(index for index, line in enumerate(lines)
                        if line == "positional arguments:")
            return lines[:blank], lines[blank:body], lines[body:]

        ref_usage, ref_desc, ref_rest = split_help(reference)
        new_usage, new_desc, new_rest = split_help(produced)
        # 説明行と残りの節は 1 バイトも変わらない
        self.assertEqual(ref_desc, new_desc)
        # usage の項目の一覧は、--html-file が 1 個増えた差だけ
        def usage_tokens(usage_lines):
            body = " ".join(usage_lines).split("usage: sieve-referee-diff", 1)[1]
            return re.findall(r"\[[^\]]*\]|\b(?:old|new)\b", body)
        old_tokens = usage_tokens(ref_usage)
        new_tokens = usage_tokens(new_usage)
        at = old_tokens.index("[--json-file JSON_FILE]") + 1
        self.assertEqual(new_tokens,
                         old_tokens[:at] + ["[--html-file HTML_FILE]"]
                         + old_tokens[at:])
        # 位置引数の 2 行は置き換わり、--html-file の段落が 1 箇所に
        # 挿わる。それ以外の行は 1 行も変わらない。
        matcher = difflib.SequenceMatcher(None, ref_rest, new_rest,
                                          autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            removed = ref_rest[i1:i2]
            added = new_rest[j1:j2]
            if added == NEW_POSITIONAL_LINES:
                self.assertEqual(removed, OLD_POSITIONAL_LINES)
            else:
                self.assertEqual(removed, [])
                self.assertEqual(added, HTML_OPTION_LINES, added)


class TestFlatCliMatchesThe170Distribution(unittest.TestCase):
    """sieve-referee(平らな CLI)の出力も 1.7.0 とバイト一致する。"""

    maxDiff = None

    def _run_cli(self, args, cwd=REPO_ROOT):
        return subprocess.run(
            [sys.executable, "-m", "sieve_referee.cli"] + args,
            capture_output=True, cwd=str(cwd))

    def test_json_stdout_matches_the_170_distribution(self):  # RF-T46
        proc = self._run_cli(["./testdocs", "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_fold(proc.stdout),
                         _reference("cli_json.json"))

    def test_standalone_report_matches_the_170_distribution(self):  # RF-T47
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "reports"
            proc = self._run_cli(["./testdocs", "--standalone",
                                  "--output-dir", str(out_dir)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            produced = (out_dir / "sieve_dashboard_standalone.html")
            self.assertEqual(produced.read_bytes(),
                             _reference("cli_standalone.html"))

    def test_audit_lane_matches_the_170_distribution(self):  # RF-T48
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "audit_docs"
            docs.mkdir()
            (docs / "claim.txt").write_bytes(AUDIT_TEXT.encode("utf-8"))
            sentence = AUDIT_TEXT.split("。")[0] + "。"
            tags = {hashlib.sha256(
                sentence.strip().encode("utf-8")).hexdigest(): AUDIT_BACKING}
            tags_path = docs / "tags.json"
            tags_path.write_text(json.dumps(tags, ensure_ascii=False,
                                            indent=2), encoding="utf-8")
            proc = self._run_cli([str(docs), "--audit", "--audit-tags",
                                  str(tags_path), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(_fold(proc.stdout),
                             _reference("audit_json.json"))
            proc = self._run_cli([str(docs), "--audit", "--audit-tags",
                                  str(tags_path)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(_fold(proc.stdout),
                             _reference("audit_human.txt"))


class TestWheelCarriesDocumentInputsAndHtml(unittest.TestCase):

    def test_wheel_installs_and_runs_document_inputs_and_html(self):  # RF-T49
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
            # python -I: the installed wheel is imported, not the tree
            probe = subprocess.run(
                [str(py), "-I", "-c",
                 "import sieve_referee; print(sieve_referee.__version__)"],
                capture_output=True, cwd=str(REPO_ROOT))
            self.assertEqual(probe.returncode, 0, probe.stderr)
            self.assertEqual(probe.stdout.decode("utf-8").strip(), "1.8.0")

            samples = tmp / "samples"
            samples.mkdir()
            (samples / "o.md").write_bytes(O_MD.encode("utf-8"))
            (samples / "n.md").write_bytes(N_MD.encode("utf-8"))
            (samples / "o.docx").write_bytes(build_docx(
                _wp(_wr("地球は丸い。"))
                + _wp(_wr("月は地球の衛星である。全ての鳥は飛べる。"))))
            (samples / "c.docx").write_bytes(build_docx(
                _wp(_wr("地球は丸い。") + '<w:commentReference w:id="1"/>'),
                comments=True))
            (samples / "fake.docx").write_bytes("ただのテキストです。"
                                                .encode("utf-8"))

            def wheel_run(args):
                return subprocess.run(
                    [str(py), "-I", "-m", "sieve_referee.diff_cli"] + args,
                    capture_output=True, cwd=str(REPO_ROOT))

            # the document input runs through the installed wheel
            run = wheel_run([str(samples / "o.docx"),
                             str(samples / "n.md"), "--lang", "ja"])
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("REPLACED", run.stdout.decode("utf-8"))
            run = wheel_run([str(samples / "c.docx"),
                             str(samples / "n.md"), "--lang", "ja"])
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("docx_skipped comments",
                          run.stdout.decode("utf-8"))
            # the html report is written, deterministic and standalone
            html1 = tmp / "r1.html"
            html2 = tmp / "r2.html"
            run = wheel_run([str(samples / "o.md"), str(samples / "n.md"),
                             "--lang", "ja", "--html-file", str(html1)])
            self.assertEqual(run.returncode, 0, run.stderr)
            run = wheel_run([str(samples / "o.md"), str(samples / "n.md"),
                             "--lang", "ja", "--html-file", str(html2)])
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(html1.read_bytes(), html2.read_bytes())
            html = html1.read_text(encoding="utf-8")
            self.assertNotIn("<script", html)
            self.assertIn("POLARITY_FLIPPED", html)
            # broken documents keep the documented exit code
            run = wheel_run([str(samples / "fake.docx"),
                             str(samples / "n.md")])
            self.assertEqual(run.returncode, 2)
            self.assertIn("not_zip", run.stderr.decode("utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
