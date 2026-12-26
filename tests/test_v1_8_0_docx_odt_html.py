"""The v1.8.0 lane: Word/ODT document inputs and the HTML report.

Every expectation of this lane runs as an automated test: .docx/.odt
extraction with the standard library only (body paragraphs joined with
one blank line, table cells in body order, tracked-change deletions
excluded and insertions kept, tabs and line breaks preserved), the
closed skip/error vocabularies and their notifications on stdout, the
exit-2 guards for broken documents (no output file), the same results
from a document and from an equivalent .md input, and the
self-contained deterministic HTML report (no script, no external
loads, HTML-escaped text, per-item review status).

Fixture documents are built with zipfile inside these tests (minimal
document packages, fixed timestamps, inline XML strings).
"""
import difflib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sieve_referee import DOC_ERROR_WORDS, DOC_SKIPPED_KINDS  # noqa: E402

O_TEXT = "地球は丸い。"
OLD_PARA = "月は地球の衛星である。全ての鳥は飛べる。"
NEW_PARA = "月は地球の衛星ではない。全ての鳥は飛べる。新しい文。"
O_MD = O_TEXT + "\n\n" + OLD_PARA + "\n"
N_MD = O_TEXT + "\n\n" + NEW_PARA + "\n"

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_ODF_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_ODF_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_ODF_DRAW = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
_ODF_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_MATHML_NS = "http://www.w3.org/1998/Math/MathML"

_DOCX_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType='
    '"application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml'
    '.document.main+xml"/>'
    '<Override PartName="/word/comments.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml'
    '.comments+xml"/>'
    '</Types>')
_DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package'
    '/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org'
    '/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>')
_DOCX_COMMENTS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:comments xmlns:w="%s">'
    '<w:comment w:id="1" w:author="a"><w:p><w:r><w:t>確認のメモ。</w:t>'
    '</w:r></w:p></w:comment></w:comments>' % _W_NS)


def _xml_escape(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o600 << 16
            if isinstance(data, str):
                data = data.encode("utf-8")
            zf.writestr(info, data)
    return buf.getvalue()


def _wp(inner=""):
    return "<w:p>%s</w:p>" % inner


def _wr(text):
    return ('<w:r><w:t xml:space="preserve">%s</w:t></w:r>'
            % _xml_escape(text))


def _wdel(text):
    return ('<w:del w:id="1" w:author="a" w:date="2000-01-01T00:00:00Z">'
            '<w:r><w:delText xml:space="preserve">%s</w:delText></w:r>'
            '</w:del>' % _xml_escape(text))


def _wins(text):
    return ('<w:ins w:id="2" w:author="a" w:date="2000-01-01T00:00:00Z">'
            '<w:r><w:t xml:space="preserve">%s</w:t></w:r></w:ins>'
            % _xml_escape(text))


def _docx_document(body_inner):
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="%s" xmlns:r="%s" '
            'xmlns:m="http://schemas.openxmlformats.org/officeDocument'
            '/2006/math"><w:body>%s</w:body></w:document>'
            % (_W_NS, _R_NS, body_inner))


def build_docx(body_inner, comments=False, extra_members=None):
    members = {
        "[Content_Types].xml": _DOCX_CONTENT_TYPES,
        "_rels/.rels": _DOCX_RELS,
        "word/document.xml": _docx_document(body_inner),
    }
    if comments:
        members["word/comments.xml"] = _DOCX_COMMENTS_XML
    if extra_members:
        members.update(extra_members)
    return _zip_bytes(members)


def _otp(text):
    return "<text:p>%s</text:p>" % _xml_escape(text)


def _odt_content(body_inner):
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-content xmlns:office="%s" xmlns:text="%s" '
            'xmlns:draw="%s" xmlns:table="%s" xmlns:math="%s">'
            '<office:body><office:text>%s</office:text></office:body>'
            '</office:document-content>'
            % (_ODF_OFFICE, _ODF_TEXT, _ODF_DRAW, _ODF_TABLE, _MATHML_NS,
               body_inner))


def build_odt(body_inner, extra_members=None):
    members = {
        "mimetype": "application/vnd.oasis.opendocument.text",
        "content.xml": _odt_content(body_inner),
    }
    if extra_members:
        members.update(extra_members)
    return _zip_bytes(members)


def sha_of(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


class _CliCase(unittest.TestCase):
    """Subprocess runs of the diff CLI inside a fixture directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.work = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name, data):
        path = self.work / name
        if isinstance(data, str):
            path.write_bytes(data.encode("utf-8"))
        else:
            path.write_bytes(data)
        return name

    def _run(self, args):
        # 子プロセスにもリポジトリの木を見せる(取り替え用の環境で走る)。
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
        return subprocess.run(
            [sys.executable, "-m", "sieve_referee.diff_cli"] + args,
            capture_output=True, cwd=str(self.work), env=env)


class TestDocumentInputs(_CliCase):
    """.docx/.odt の入力は、同じ内容の .md と同じ結果になる。"""

    def _pair(self, old_name, new_name, extra=(), out="result.json"):
        proc = self._run([old_name, new_name, "--lang", "ja",
                          "--json-file", out] + list(extra))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(
            (self.work / out).read_text(encoding="utf-8"))

    def _pair_facts(self, payload):
        """版の数・変更・タグを、入力の sha や版の値と切り離して返す。"""
        counts = dict(payload["counts"])
        counts.pop("tags")
        return (payload["lang"], counts,
                payload["changes"], payload["queue"])

    def test_docx_pair_matches_the_md_pair(self):  # RF-T14
        self._write("o.md", O_MD)
        self._write("n.md", N_MD)
        self._write("o.docx", build_docx(
            _wp(_wr(O_TEXT)) + _wp(_wr(OLD_PARA))))
        self._write("n.docx", build_docx(
            _wp(_wr(O_TEXT)) + _wp(_wr(NEW_PARA))))
        md = self._pair("o.md", "n.md", out="md.json")
        docx = self._pair("o.docx", "n.docx", out="docx.json")
        self.assertEqual(self._pair_facts(md), self._pair_facts(docx))
        counts = docx["counts"]
        self.assertEqual(
            (counts["replaced"], counts["added"], counts["removed"],
             counts["moved"], counts["unchanged"]), (1, 1, 0, 0, 2))
        self.assertEqual(counts["tags"]["POLARITY_FLIPPED"], 1)
        self.assertEqual(counts["tags"]["ADDED_SENTENCE"], 1)
        replaced = docx["changes"][0]
        # 実測値どおり: 置換の旧は「月は地球の衛星である。」
        self.assertEqual(replaced["old"]["text"], "月は地球の衛星である。")
        self.assertEqual(replaced["new"]["text"], "月は地球の衛星ではない。")
        # 文の位置は、取り出したテキスト内の位置。この fixture は
        # .md の内容と一致するため、位置もハッシュも同じになる。
        self.assertEqual(docx["changes"], md["changes"])
        self.assertEqual(
            (replaced["old"]["start"], replaced["old"]["end"]), (8, 19))
        self.assertEqual(
            (replaced["new"]["start"], replaced["new"]["end"]), (8, 20))

    def test_odt_pair_matches_the_md_pair(self):  # RF-T15
        self._write("o.md", O_MD)
        self._write("n.md", N_MD)
        self._write("o.odt", build_odt(_otp(O_TEXT) + _otp(OLD_PARA)))
        self._write("n.odt", build_odt(_otp(O_TEXT) + _otp(NEW_PARA)))
        md = self._pair("o.md", "n.md", out="md.json")
        odt = self._pair("o.odt", "n.odt", out="odt.json")
        self.assertEqual(self._pair_facts(md), self._pair_facts(odt))
        self.assertEqual(odt["changes"], md["changes"])

    def test_deleted_side_is_not_extracted_and_insertions_are(self):  # RF-T16
        from sieve_referee.doc_input import read_document_text
        deleted = build_docx(_wp(_wr(O_TEXT)) + _wp(_wdel(OLD_PARA)))
        text, notices = read_document_text(deleted, "o.docx", ".docx")
        self.assertNotIn(OLD_PARA, text)
        self.assertIn(O_TEXT, text)
        self.assertIn("docx_skipped tracked_deletions", notices)
        inserted = build_docx(_wp(_wr(O_TEXT)) + _wp(_wins(OLD_PARA)))
        text, notices = read_document_text(inserted, "o.docx", ".docx")
        self.assertIn(OLD_PARA, text)
        self.assertNotIn("docx_skipped tracked_deletions", notices)

    def test_deleted_side_is_not_extracted_through_the_cli(self):  # RF-T17
        self._write("del.docx", build_docx(
            _wp(_wr(O_TEXT)) + _wp(_wdel(OLD_PARA))))
        self._write("n.md", N_MD)
        proc = self._run(["del.docx", "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout.decode("utf-8")
        self.assertNotIn(OLD_PARA, out)
        self.assertIn("docx_skipped tracked_deletions", out)

    def test_tabs_breaks_and_spaces_survive_extraction(self):  # RF-T18
        from sieve_referee.doc_input import read_document_text
        docx_text = "行前\t行後\n改行後。"
        docx = build_docx(_wp(_wr("行前") + "<w:tab/>" + _wr("行後")
                              + "<w:br/>" + _wr("改行後。")))
        text, _notices = read_document_text(docx, "t.docx", ".docx")
        self.assertEqual(text, docx_text)
        odt = build_odt("<text:p>行前<text:tab/>行後</text:p>"
                        "<text:p>改行後。</text:p>")
        text, _notices = read_document_text(odt, "t.odt", ".odt")
        self.assertEqual(text, "行前\t行後\n\n改行後。")
        odt = build_odt("<text:p>語<text:s text:c=\"3\"/>続き</text:p>")
        text, _notices = read_document_text(odt, "s.odt", ".odt")
        self.assertEqual(text, "語   続き")

    def test_table_cell_paragraphs_keep_the_body_order(self):  # RF-T19
        from sieve_referee.doc_input import read_document_text
        table = ("<w:tbl><w:tr><w:tc>%s</w:tc><w:tc>%s</w:tc></w:tr></w:tbl>"
                 % (_wp(_wr("セル一")), _wp(_wr("セル二"))))
        docx = build_docx(_wp(_wr("表の前")) + table + _wp(_wr("表の後")))
        text, _notices = read_document_text(docx, "t.docx", ".docx")
        self.assertEqual(text, "表の前\n\nセル一\n\nセル二\n\n表の後")
        odt_table = ("<table:table><table:table-row>"
                     "<table:table-cell>%s</table:table-cell>"
                     "<table:table-cell>%s</table:table-cell>"
                     "</table:table-row></table:table>"
                     % (_otp("セル一"), _otp("セル二")))
        odt = build_odt(_otp("表の前") + odt_table + _otp("表の後"))
        text, _notices = read_document_text(odt, "t.odt", ".odt")
        self.assertEqual(text, "表の前\n\nセル一\n\nセル二\n\n表の後")

    def test_headings_and_list_items_are_paragraphs(self):  # RF-T20
        from sieve_referee.doc_input import read_document_text
        odt = build_odt('<text:h text:outline-level="1">見出し</text:h>'
                        "<text:list><text:list-item>%s</text:list-item>"
                        "</text:list>" % _otp("項目の文。"))
        text, _notices = read_document_text(odt, "h.odt", ".odt")
        self.assertEqual(text, "見出し\n\n項目の文。")

    def test_math_text_is_never_extracted(self):  # RF-T21
        from sieve_referee.doc_input import read_document_text
        docx = build_docx(_wp(_wr("式は") + "<m:oMath><m:t>E</m:t></m:oMath>"
                              + _wr("である。")))
        text, notices = read_document_text(docx, "m.docx", ".docx")
        self.assertEqual(text, "式はである。")
        self.assertIn("docx_skipped math", notices)

    def test_mixed_md_and_document_inputs_work(self):  # RF-T22
        self._write("n.md", N_MD)
        self._write("o.docx", build_docx(
            _wp(_wr(O_TEXT)) + _wp(_wr(OLD_PARA))))
        proc = self._run(["o.docx", "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[1] REPLACED", proc.stdout.decode("utf-8"))


class TestSkipNotificationsAndVocabulary(_CliCase):
    """取り出さなかった種類は、閉じた語彙の通知の行で出る。"""

    def test_all_kind_markers_are_detected_in_canonical_order(self):  # RF-T23
        from sieve_referee.doc_input import read_document_text
        body = (
            _wp(_wr("本文。")
                + "<w:drawing/>" + "<w:pict/>" + "<w:object/>")
            + _wp("<m:oMath/>")
            + _wp("<w:sectPr><w:headerReference w:type=\"default\" r:id=\"rId2\"/>"
                  "<w:footerReference w:type=\"default\" r:id=\"rId3\"/></w:sectPr>")
            + _wp(_wr("文。") + "<w:footnoteReference w:id=\"2\"/>"
                  "<w:endnoteReference w:id=\"3\"/>")
            + _wp(_wr("文。") + "<w:commentReference w:id=\"1\"/>")
            + _wp(_wdel("消える。")))
        docx = build_docx(body, comments=True)
        _text, notices = read_document_text(docx, "all.docx", ".docx")
        self.assertEqual(notices, tuple(
            "docx_skipped %s" % kind for kind in DOC_SKIPPED_KINDS))
        odt_body = (
            "<text:p>本文。<draw:frame/><draw:image/><draw:object/></text:p>"
            "<text:p>式。<math:math/></text:p>"
            "<text:p>注。<office:annotation/></text:p>"
            "<text:p>脚注。<text:note><text:note-citation>1</text:note-citation>"
            "<text:note-body><text:p>本体。</text:p></text:note-body>"
            "</text:note></text:p>"
            "<text:tracked-changes><text:changed-region "
            "text:id=\"ct1\"><text:deletion><text:p>削除。</text:p>"
            "</text:deletion></text:changed-region></text:tracked-changes>")
        odt = build_odt(odt_body)
        _text, notices = read_document_text(odt, "all.odt", ".odt")
        # ヘッダー/フッターは content.xml には現れない(.docx だけの種別)。
        self.assertEqual(notices, tuple(
            "odt_skipped %s" % kind for kind in DOC_SKIPPED_KINDS
            if kind != "headers_footers"))

    def test_comment_notice_prints_after_the_input_line(self):  # RF-T24
        self._write("c.docx", build_docx(
            _wp(_wr(O_TEXT) + "<w:commentReference w:id=\"1\"/>"),
            comments=True))
        self._write("n.md", N_MD)
        proc = self._run(["c.docx", "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.decode("utf-8").splitlines()
        old_index = next(index for index, line in enumerate(lines)
                         if line.startswith("old: c.docx "))
        self.assertEqual(lines[old_index + 1], "docx_skipped comments")

    def test_odt_notice_uses_the_odt_prefix(self):  # RF-T25
        self._write("c.odt", build_odt(
            "<text:p>注。<office:annotation/>ある。</text:p>"))
        self._write("n.md", N_MD)
        proc = self._run(["c.odt", "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("odt_skipped comments",
                      proc.stdout.decode("utf-8"))


class TestDocumentErrors(_CliCase):
    """壊れた文書は語彙の語と終了コード 2 で止まり、出力ファイルを
    描かない。"""

    def _assert_error(self, proc, word, name):
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertEqual(proc.stderr.decode("utf-8").replace("\r\n", "\n"),
                         "Error: %s: %s\n" % (word, name))

    def test_broken_documents_stop_with_the_vocabulary_words(self):  # RF-T26
        triggered = set()
        cases = [
            ("not_zip", self._write("fake.docx", "ただのテキストです。")),
            ("no_body_xml", self._write("nopart.docx", _zip_bytes(
                {"[Content_Types].xml": _DOCX_CONTENT_TYPES}))),
            ("bad_xml", self._write("badxml.docx", build_docx(
                "<w:p><w:r><w:t>壊れた節<x></w:p>"))),
            ("too_large", self._write("big.docx", build_docx(
                _wp(_wr("x" * (33 * 1024 * 1024 + 1)))))),
        ]
        for word, name in cases:
            with self.subTest(word=word):
                self._assert_error(self._run([name, "n.md"]), word, name)
                triggered.add(word)
        self.assertEqual(triggered, set(DOC_ERROR_WORDS))

    def test_too_large_is_caught_before_extraction(self):  # RF-T27
        # 宣言サイズが上限を超える文書は、XML を読む前に止まる
        # (zip 爆弾の対策)。zip ヘッダーの展開後サイズを上限超えの値に
        # 書き替えて、宣言を見ただけで止まることを確かめる。
        name = self._write("bomb.docx", build_docx(_wp(_wr("本文。"))))
        raw = bytearray((self.work / name).read_bytes())
        name_bytes = b"word/document.xml"
        local = central = -1
        pos = raw.find(name_bytes)
        while pos != -1:
            if raw[pos - 30:pos - 26] == b"PK\x03\x04":
                local = pos - 30
            elif raw[pos - 46:pos - 42] == b"PK\x01\x02":
                central = pos - 46
            pos = raw.find(name_bytes, pos + 1)
        self.assertGreaterEqual(local, 0)
        self.assertGreaterEqual(central, 0)
        huge = (33 * 1024 * 1024).to_bytes(4, "little")
        raw[local + 22:local + 26] = huge     # 局所ヘッダーの展開後サイズ
        raw[central + 24:central + 28] = huge  # 中央ディレクトリの同項目
        (self.work / name).write_bytes(bytes(raw))
        proc = self._run([name, "n.md"])
        self._assert_error(proc, "too_large", name)

    def test_errors_draw_no_output_file(self):  # RF-T28
        name = self._write("fake.docx", "ただのテキストです。")
        proc = self._run([name, "n.md", "--json-file", "out.json",
                          "--html-file", "out.html"])
        self._assert_error(proc, "not_zip", name)
        self.assertFalse((self.work / "out.json").exists())
        self.assertFalse((self.work / "out.html").exists())

    def test_originals_stay_untouched(self):  # RF-T29
        name = self._write("c.docx", build_docx(
            _wp(_wr(O_TEXT)), comments=True))
        before = (self.work / name).read_bytes()
        self._write("n.md", N_MD)
        proc = self._run([name, "n.md", "--lang", "ja",
                          "--json-file", "r.json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((self.work / name).read_bytes(), before)

    def test_zip_members_with_dotdot_paths_are_only_read(self):  # RF-T30
        escaped = self.work.parent / ("escaped_%d.txt" % os.getpid())
        name = self._write("evil.docx", build_docx(
            _wp(_wr(O_TEXT)),
            extra_members={"../evil.txt": "外に出てはいけない。"}))
        self._write("n.md", N_MD)
        proc = self._run([name, "n.md", "--lang", "ja"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(escaped.exists())
        self.assertFalse((self.work / ".." / "evil.txt").exists())


class TestHtmlReport(_CliCase):
    """--html-file は自己完結の HTML 1 ファイルを決定的に書き出す。"""

    def _html(self, extra=(), inputs=("o.md", "n.md"), out="r.html"):
        self._write("o.md", O_MD)
        self._write("n.md", N_MD)
        proc = self._run(list(inputs) + ["--html-file", out]
                         + list(extra))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return (self.work / out).read_bytes()

    def test_reference_pair_report_is_deterministic_and_standalone(self):  # RF-T31
        one = self._html(extra=["--lang", "ja"], out="one.html")
        two = self._html(extra=["--lang", "ja"], out="two.html")
        self.assertEqual(one, two)
        html = one.decode("utf-8")
        self.assertNotIn("<script", html)
        self.assertNotIn('href="http', html)
        self.assertNotIn("<iframe", html)
        self.assertIn("POLARITY_FLIPPED", html)
        self.assertIn("ADDED_SENTENCE", html)
        self.assertIn("月は地球の衛星ではない。", html)
        self.assertIn("タグのない変更も出力されます(タグがないことは、"
                      "変化がないことではありません)。", html)
        self.assertNotIn("\r", html)
        self.assertTrue(html.endswith("</html>\n"))
        # 入力の名前は末尾のみ。パスそのものは載らない。
        self.assertNotIn(str(self.work), html)
        self.assertIn("<code>o.md</code>", html)
        self.assertIn("<code>n.md</code>", html)

    def test_existing_output_target_stops_with_exit_two(self):  # RF-T32
        self._html(extra=["--lang", "ja"])
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--html-file", "r.html"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("already exists", proc.stderr.decode("utf-8"))

    def test_special_characters_are_escaped(self):  # RF-T33
        self._write("o.md", "a<b & c。だ。")
        self._write("n.md", "a<b & d。だ。")
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--html-file", "esc.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "esc.html").read_text(encoding="utf-8")
        self.assertIn("a&lt;b &amp; c。", html)
        self.assertNotIn("a<b", html)
        self.assertNotIn("<script", html)

    def test_only_and_order_are_respected(self):  # RF-T34
        old = ("本剤は成人の30%に効果があった（n=120、2025年調査）。"
               "副作用はない。ただし高齢者は対象外である。")
        new = ("本剤は成人の50%に効果があった。副作用は必ずない。"
               "高齢者にも使える。2026年に追加調査を行った。")
        self._write("o.md", old)
        self._write("n.md", new)
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--only", "NUMBER_CHANGED",
                          "--html-file", "only.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "only.html").read_text(encoding="utf-8")
        self.assertIn("NUMBER_CHANGED", html)
        # キューは 1 項目に絞られる(要約の件数は全変更のまま、本文と同じ)。
        self.assertEqual(html.count("<article"), 1)
        self.assertEqual(html.count('class="status'), 1)
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--order", "density",
                          "--html-file", "dense.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "dense.html").read_text(encoding="utf-8")
        first = html.index("<article")
        self.assertLess(html.index("NUMBER_CHANGED", first),
                        html.index("副作用は必ずない。"))

    def test_review_status_appears_per_item(self):  # RF-T35
        review = {sha_of("月は地球の衛星ではない。"):
                  {"status": "checked", "note": "利用者の確認"}}
        self._write("o.md", O_MD)
        self._write("n.md", N_MD)
        self._write("review.json", json.dumps(review, ensure_ascii=False))
        proc = self._run(["o.md", "n.md", "--lang", "ja",
                          "--review", "review.json",
                          "--html-file", "rv.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "rv.html").read_text(encoding="utf-8")
        self.assertIn("checked", html)
        self.assertIn("pending", html)

    def test_html_follows_the_language_profile(self):  # RF-T36
        html = self._html(extra=["--lang", "ja"], out="ja.html").decode("utf-8")
        self.assertIn('lang="ja"', html)
        self.assertIn("要約", html)
        self.assertIn("版の比較の観測", html)
        html = self._html(extra=["--lang", "en"], out="en.html").decode("utf-8")
        self.assertIn('lang="en"', html)
        self.assertIn("Summary", html)
        self.assertIn("Version Diff", html)
        # 末尾の一文は、本文出力と同じ文言・言語(日本語)で置く。
        self.assertIn("タグのない変更も出力されます", html)

    def test_document_notices_appear_in_the_html(self):  # RF-T37
        self._write("c.docx", build_docx(
            _wp(_wr(O_TEXT) + "<w:commentReference w:id=\"1\"/>"),
            comments=True))
        self._write("n.md", N_MD)
        proc = self._run(["c.docx", "n.md", "--lang", "ja",
                          "--html-file", "notice.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "notice.html").read_text(encoding="utf-8")
        self.assertIn("docx_skipped comments", html)

    def test_empty_queue_report_stays_deterministic(self):  # RF-T38
        self._write("same.md", O_MD)
        proc = self._run(["same.md", "same.md", "--lang", "ja",
                          "--html-file", "zero.html"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (self.work / "zero.html").read_text(encoding="utf-8")
        self.assertIn("キューの項目はありません", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
