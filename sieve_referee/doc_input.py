"""sieve_referee.doc_input — Word(.docx)・ODT(.odt) から本文の段落を取り出す。

標準ライブラリの zipfile と xml だけで読む。本文の段落を、段落の間を
空行 1 つ("\n\n")でつないだ .md と同じ形のテキストにする。取り出した
テキストは、以降の文分割・対応づけ・タグの既存の処理にそのまま渡る。

取り出すもの:
- .docx: word/document.xml の w:p の文字(w:t。w:tab はタブ、w:br は改行)。
  表のセルの段落も本文の順で含める。w:ins の中の文字は含める。
- .odt: content.xml の text:p・text:h(text:s は空白、text:tab はタブ、
  text:line-break は改行)。表のセルの段落も本文の順で含める。

取り出さないもの(種類を DOC_SKIPPED_KINDS の語で通知する):
画像・図・数式・ヘッダー/フッター・脚注・コメント・変更履歴の削除側
(.docx の w:del の文字は含めない)。

誤りは DiffInputError(CLI は終了コード 2)で返し、語は DOC_ERROR_WORDS の
閉じた語彙に限る。zip メンバーはメモリ内で読むだけなので、メンバーの
パスに .. や絶対パスがあってもファイルとして書き出されることはない。
展開後の本文 XML が上限を超えるときは、読む前に宣言サイズを確かめて
止める。
"""
import io
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import List, Set, Tuple

from .diff_engine import DiffInputError

# 展開後の本文 XML の上限(バイト)。
_DOC_SIZE_LIMIT = 32 * 1024 * 1024

DOCX_BODY_PART = "word/document.xml"
ODT_BODY_PART = "content.xml"

# 取り出さなかった要素の種類(閉じた語彙・宣言順)。通知の行はこの順に出る。
DOC_SKIPPED_KINDS = (
    "images",
    "math",
    "headers_footers",
    "footnotes",
    "comments",
    "tracked_deletions",
)

# 文書の誤りの語(閉じた語彙・宣言順)。
DOC_ERROR_WORDS = (
    "not_zip",
    "no_body_xml",
    "bad_xml",
    "too_large",
)

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_DRAW = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_MATHML = "http://www.w3.org/1998/Math/MathML"

# .docx の本文の文字を集めない部分木(種別は通知の対象)。
_DOCX_TEXT_SKIPS = (
    "{%s}del" % _W,          # 変更履歴の削除側
    "{%s}drawing" % _W,      # 図(画像・図形・グラフ・テキストボックス)
    "{%s}pict" % _W,         # VML の図
    "{%s}object" % _W,       # 埋め込みオブジェクト
    "{%s}oMath" % _M,        # 数式
    "{%s}oMathPara" % _M,    # 数式(段落形)
)

# .docx で段落をたどってよい構造(表のセル・コンテンツ コントロール)。
_DOCX_WALK_THROUGH = (
    "{%s}tbl" % _W,
    "{%s}tr" % _W,
    "{%s}tc" % _W,
    "{%s}sdt" % _W,
    "{%s}sdtContent" % _W,
)

# .odt の段落の中で、文字として集めない部分木。
_ODT_TEXT_SKIPS = (
    "{%s}frame" % _DRAW,
    "{%s}image" % _DRAW,
    "{%s}object" % _DRAW,
    "{%s}annotation" % _OFFICE,
    "{%s}annotation-end" % _OFFICE,
    "{%s}note" % _TEXT,
    "{%s}tracked-changes" % _TEXT,
    "{%s}changed-region" % _TEXT,
    "{%s}math" % _MATHML,
)

# .odt で段落をたどってよい構造(リスト・節・表)。
_ODT_WALK_THROUGH = (
    "{%s}list" % _TEXT,
    "{%s}list-item" % _TEXT,
    "{%s}list-header" % _TEXT,
    "{%s}section" % _TEXT,
    "{%s}table" % _TABLE,
    "{%s}table-row" % _TABLE,
    "{%s}table-header-rows" % _TABLE,
    "{%s}table-row-group" % _TABLE,
    "{%s}table-cell" % _TABLE,
    "{%s}covered-table-cell" % _TABLE,
)

# .odt の本文に現れる、取り出さない要素と種別の対応。
_ODT_KIND_MARKERS = {
    "{%s}frame" % _DRAW: "images",
    "{%s}image" % _DRAW: "images",
    "{%s}object" % _DRAW: "images",
    "{%s}math" % _MATHML: "math",
    "{%s}note" % _TEXT: "footnotes",
    "{%s}annotation" % _OFFICE: "comments",
    "{%s}annotation-end" % _OFFICE: "comments",
    "{%s}tracked-changes" % _TEXT: "tracked_deletions",
    "{%s}changed-region" % _TEXT: "tracked_deletions",
}


def read_document_text(raw: bytes, display: str, suffix: str,
                       ) -> Tuple[str, Tuple[str, ...]]:
    """文書のバイト列から(本文テキスト, 通知の行の列)を返す。

    suffix は ".docx" か ".odt"。通知の行は "docx_skipped comments" の形で、
    DOC_SKIPPED_KINDS の宣言順に並ぶ。誤りは DiffInputError。
    """
    if suffix == ".odt":
        return _read_odt(raw, display)
    return _read_docx(raw, display)


def _ordered_kinds(kinds: Set[str]) -> Tuple[str, ...]:
    return tuple(kind for kind in DOC_SKIPPED_KINDS if kind in kinds)


def _doc_notice_lines(suffix: str, kinds: Tuple[str, ...]) -> Tuple[str, ...]:
    prefix = "odt_skipped" if suffix == ".odt" else "docx_skipped"
    return tuple("%s %s" % (prefix, kind) for kind in kinds)


def _read_body_xml(raw: bytes, display: str, part: str) -> ET.Element:
    """zip を開いて本文の XML を読み、解釈済みの木で返す。

    壊れた zip は not_zip・本文の部品がなければ no_body_xml・XML を
    解釈できないときは bad_xml・大きすぎるときは too_large。
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError):
        raise DiffInputError("not_zip: %s" % display)
    with archive:
        names = archive.namelist()
        if part not in names:
            raise DiffInputError("no_body_xml: %s" % display)
        info = archive.getinfo(part)
        if info.file_size > _DOC_SIZE_LIMIT:
            raise DiffInputError("too_large: %s" % display)
        try:
            with archive.open(part) as body:
                payload = body.read(_DOC_SIZE_LIMIT + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError,
                OSError):
            raise DiffInputError("not_zip: %s" % display)
    if len(payload) > _DOC_SIZE_LIMIT:
        raise DiffInputError("too_large: %s" % display)
    try:
        return ET.fromstring(payload)
    except (ET.ParseError, ValueError):
        raise DiffInputError("bad_xml: %s" % display)


def _join_paragraphs(paragraphs: List[str]) -> str:
    """段落を空行 1 つ("\n\n")でつなぐ(.md の入力と同じ形)。"""
    return "\n\n".join(paragraphs)


# ---------------------------------------------------------------------------
# .docx
# ---------------------------------------------------------------------------

def _read_docx(raw: bytes, display: str) -> Tuple[str, Tuple[str, ...]]:
    root = _read_body_xml(raw, display, DOCX_BODY_PART)
    body = root.find("{%s}body" % _W)
    if body is None:
        raise DiffInputError("no_body_xml: %s" % display)
    kinds: Set[str] = set()
    for element in root.iter():
        tag = element.tag
        if tag == "{%s}commentReference" % _W:
            kinds.add("comments")
        elif tag in ("{%s}footnoteReference" % _W,
                     "{%s}endnoteReference" % _W):
            kinds.add("footnotes")
        elif tag in ("{%s}drawing" % _W, "{%s}pict" % _W, "{%s}object" % _W):
            kinds.add("images")
        elif tag in ("{%s}oMath" % _M, "{%s}oMathPara" % _M):
            kinds.add("math")
        elif tag in ("{%s}headerReference" % _W,
                     "{%s}footerReference" % _W):
            kinds.add("headers_footers")
        elif tag == "{%s}del" % _W:
            kinds.add("tracked_deletions")
    paragraphs: List[str] = []
    _docx_collect_paragraphs(body, paragraphs)
    text = _join_paragraphs(paragraphs)
    return text, _doc_notice_lines(".docx", _ordered_kinds(kinds))


def _docx_collect_paragraphs(element, paragraphs: List[str]) -> None:
    for child in element:
        tag = child.tag
        if tag == "{%s}p" % _W:
            paragraphs.append("".join(_docx_text_parts(child)))
        elif tag in _DOCX_WALK_THROUGH:
            _docx_collect_paragraphs(child, paragraphs)
        # それ以外(sectPr・ブックマークなど)は段落を持たない


def _docx_text_parts(paragraph) -> List[str]:
    parts: List[str] = []
    _docx_walk_text(paragraph, parts)
    return parts


def _docx_walk_text(element, parts: List[str]) -> None:
    tag = element.tag
    if tag in _DOCX_TEXT_SKIPS:
        return
    if tag == "{%s}t" % _W:
        parts.append(element.text or "")
        return
    if tag == "{%s}tab" % _W:
        parts.append("\t")
        return
    if tag == "{%s}br" % _W:
        parts.append("\n")
        return
    for child in element:
        _docx_walk_text(child, parts)


# ---------------------------------------------------------------------------
# .odt
# ---------------------------------------------------------------------------

def _read_odt(raw: bytes, display: str) -> Tuple[str, Tuple[str, ...]]:
    root = _read_body_xml(raw, display, ODT_BODY_PART)
    body = root.find("{%s}body" % _OFFICE)
    if body is None:
        raise DiffInputError("no_body_xml: %s" % display)
    text_root = body.find("{%s}text" % _OFFICE)
    if text_root is None:
        raise DiffInputError("no_body_xml: %s" % display)
    kinds: Set[str] = set()
    for element in root.iter():
        kind = _ODT_KIND_MARKERS.get(element.tag)
        if kind:
            kinds.add(kind)
    paragraphs: List[str] = []
    _odt_collect_paragraphs(text_root, paragraphs)
    text = _join_paragraphs(paragraphs)
    return text, _doc_notice_lines(".odt", _ordered_kinds(kinds))


def _odt_collect_paragraphs(element, paragraphs: List[str]) -> None:
    for child in element:
        tag = child.tag
        if tag in ("{%s}p" % _TEXT, "{%s}h" % _TEXT):
            paragraphs.append("".join(_odt_text_parts(child)))
        elif tag in _ODT_WALK_THROUGH:
            _odt_collect_paragraphs(child, paragraphs)
        # text:tracked-changes や text:sequence-decls などは段落を持たない


def _odt_text_parts(paragraph) -> List[str]:
    parts: List[str] = []
    _odt_walk_text(paragraph, parts)
    return parts


def _odt_walk_text(element, parts: List[str]) -> None:
    tag = element.tag
    if tag in _ODT_TEXT_SKIPS:
        return
    if tag == "{%s}s" % _TEXT:
        count_text = element.get("{%s}c" % _TEXT) or "1"
        try:
            count = int(count_text)
        except ValueError:
            count = 1
        if count > 0:
            parts.append(" " * count)
    elif tag == "{%s}tab" % _TEXT:
        parts.append("\t")
    elif tag == "{%s}line-break" % _TEXT:
        parts.append("\n")
    if element.text:
        parts.append(element.text)
    for child in element:
        _odt_walk_text(child, parts)
        if child.tail:
            parts.append(child.tail)
