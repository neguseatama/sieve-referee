"""sieve_referee.diff_html — 版の比較の HTML 1 ファイルの組み立て(--html-file)。

自己完結の HTML 1 ファイルを作る: 外部の読み込みなし・script なし・
スタイルはインラインの <style>。文字の配色は、既存の dashboard の
図で使っている色(#f59f00 など)に合わせる。同じ入力に対してバイトまで
同じ出力(時刻・実行環境の情報を含まない。入力の名前は末尾のみ載せる)。

内容: 冒頭に要約(文の数・変更の種類ごとの数・タグごとの数)、続いて
キューの各項目。置換は旧と新を並べ、追加・削除は片側だけ。各項目には
確認の状態(pending / checked)を出す。文の本文は HTML エスケープする。
末尾の一文は、標準出力の本文と同じ文言・言語のものを置く。
"""
import html
from typing import Dict, List, Tuple

from .diff_engine import ALL_TAGS

# 画面の言葉(--lang の解決値に従う)。
_UI_WORDS = {
    "ja": {
        "title": "版の比較の観測",
        "summary": "要約",
        "queue": "キュー",
        "sentences": "文の数",
        "changes": "変更",
        "tags": "タグ",
        "files": "ファイル",
        "queue_item": "件",
        "old": "旧",
        "new": "新",
        "file": "file",
        "tags_none": "(なし)",
        "empty_queue": "(キューの項目はありません)",
    },
    "en": {
        "title": "Version Diff",
        "summary": "Summary",
        "queue": "Queue",
        "sentences": "Sentences",
        "changes": "Changes",
        "tags": "Tags",
        "files": "Files",
        "queue_item": "item(s)",
        "old": "old",
        "new": "new",
        "file": "file",
        "tags_none": "(none)",
        "empty_queue": "(no queue items)",
    },
}

# 標準出力の本文と同じ文言・言語の末尾の一文。
_TRAILING_NOTE = ("タグのない変更も出力されます"
                  "(タグがないことは、変化がないことではありません)。")

_STYLE = """body { font-family: "Noto Sans JP", "Hiragino Kaku Gothic ProN",
  "Yu Gothic UI", "Yu Gothic", "Meiryo", sans-serif; margin: 2rem auto;
  max-width: 60rem; padding: 0 1rem; color: #212529; line-height: 1.6; }
h1 { font-size: 1.4rem; border-bottom: 2px solid #dee2e6;
  padding-bottom: 0.4rem; }
h2 { font-size: 1.1rem; margin-top: 2rem; }
h3 { font-size: 1rem; margin: 1.2rem 0 0.4rem; }
.meta, .details, .side-label { color: #495057; font-size: 0.85rem; }
.notice { color: #f59f00; font-size: 0.85rem; margin: 0.2rem 0; }
code, .mono { font-family: Consolas, "Liberation Mono", Menlo, monospace;
  font-size: 0.9em; }
.tag { display: inline-block; background: #f1f3f5; border: 1px solid #dee2e6;
  border-radius: 3px; padding: 0 0.35rem; margin-right: 0.25rem;
  font-family: Consolas, "Liberation Mono", Menlo, monospace;
  font-size: 0.8rem; }
.status { font-family: Consolas, "Liberation Mono", Menlo, monospace;
  font-size: 0.8rem; }
.status-pending { color: #f59f00; }
.status-checked { color: #212529; font-weight: 600; }
.side { border: 1px solid #dee2e6; border-radius: 4px;
  padding: 0.4rem 0.7rem; margin: 0.4rem 0; }
.side p { white-space: pre-wrap; margin: 0.1rem 0 0; }
.summary { padding-left: 1.2rem; }
.empty { color: #495057; }
footer { margin-top: 2.5rem; border-top: 1px solid #dee2e6;
  padding-top: 0.8rem; color: #495057; font-size: 0.9rem; }"""


def _esc(text) -> str:
    return html.escape(str(text), quote=False)


def _join_or_none(values: List[str]) -> str:
    return ", ".join(values) if values else "(none)"


def _summary_counts(counts: Dict) -> List[str]:
    return ["replaced %d, added %d, removed %d, moved %d, unchanged %d" % (
        counts["replaced"], counts["added"], counts["removed"],
        counts["moved"], counts["unchanged"])]


def _detail_lines(details: Dict) -> List[str]:
    lines: List[str] = []
    for tag, pair in details.items():
        if "removed" in pair:
            lines.append("%s removed: %s / added: %s" % (
                tag, _join_or_none(pair["removed"]),
                _join_or_none(pair["added"])))
        else:
            flat = "; ".join("%s: %s" % (key, value)
                             for key, value in sorted(pair.items()))
            lines.append("%s %s" % (tag, flat))
    return lines


def _side(side_key: str, record, label: str) -> str:
    if record is None:
        return ""
    head = "%s [%d:%d] %s" % (label, record["start"], record["end"],
                              record["sentence_sha256"][:16])
    return ('<div class="side"><div class="side-label mono">%s</div>'
            "<p>%s</p></div>" % (_esc(head), _esc(record["text"].strip())))


def _item(change: Dict, words: Dict[str, str]) -> str:
    lines: List[str] = []
    tags = "".join('<span class="tag">%s</span>' % _esc(tag)
                   for tag in change["tags"])
    status = change["status"]
    status_class = ("status-pending" if status == "pending"
                    else "status-checked")
    head = "[%d] %s %s <span class=\"status %s\">%s</span>" % (
        change["seq"], _esc(change["kind"]), tags, status_class, _esc(status))
    lines.append("<article class=\"item\">")
    lines.append("<h3>%s</h3>" % head)
    if "file" in change:
        lines.append('<p class="meta">%s: <code>%s</code></p>' % (
            _esc(words["file"]), _esc(change["file"])))
    new_side = _side("new", change["new"], words["new"])
    old_side = _side("old", change["old"], words["old"])
    if change["kind"] == "REPLACED":
        lines.append(old_side)
        lines.append(new_side)
    elif change["kind"] == "REMOVED":
        lines.append(old_side)
    else:
        lines.append(new_side)
    for detail in _detail_lines(change["details"]):
        lines.append('<p class="details mono">%s</p>' % _esc(detail))
    lines.append("</article>")
    return "\n".join(lines)


def render_diff_html(result, old_name: str, new_name: str,
                     old_notices: Tuple[str, ...] = (),
                     new_notices: Tuple[str, ...] = ()) -> str:
    """版の比較の結果から、自己完結の HTML 1 ファイルの文字列を作る。

    old_name / new_name は入力の名前の末尾のみ。old_notices /
    new_notices は文書入力の通知の行(docx_skipped comments など)。
    """
    payload = result.payload
    counts = payload["counts"]
    lang = payload["lang"]
    words = _UI_WORDS.get(lang, _UI_WORDS["en"])
    is_directory = isinstance(payload["old_sha256"], dict)
    lines: List[str] = []
    lines.append("<!DOCTYPE html>")
    lines.append('<html lang="%s">' % _esc(lang))
    lines.append("<head>")
    lines.append('<meta charset="UTF-8">')
    lines.append("<title>%s: %s -&gt; %s</title>" % (
        _esc(words["title"]), _esc(old_name), _esc(new_name)))
    lines.append("<style>")
    lines.append(_STYLE)
    lines.append("</style>")
    lines.append("</head>")
    lines.append("<body>")
    lines.append("<h1>%s</h1>" % _esc(words["title"]))
    if is_directory:
        lines.append('<p class="meta">old: <code>%s</code> (%d file(s))<br>'
                     "new: <code>%s</code> (%d file(s))</p>" % (
                         _esc(old_name), len(payload["old_sha256"]),
                         _esc(new_name), len(payload["new_sha256"])))
    else:
        lines.append('<p class="meta">old: <code>%s</code> sha256: '
                     "<code>%s</code><br>new: <code>%s</code> sha256: "
                     "<code>%s</code></p>" % (
                         _esc(old_name), payload["old_sha256"],
                         _esc(new_name), payload["new_sha256"]))
    for notice in old_notices:
        lines.append('<p class="notice mono">%s</p>' % _esc(notice))
    for notice in new_notices:
        lines.append('<p class="notice mono">%s</p>' % _esc(notice))
    lines.append("<section>")
    lines.append("<h2>%s</h2>" % _esc(words["summary"]))
    lines.append('<ul class="summary">')
    if lang == "ja":
        lines.append("<li>%s: %s %d・%s %d</li>" % (
            _esc(words["sentences"]), _esc(words["old"]),
            result.old_sentence_count, _esc(words["new"]),
            result.new_sentence_count))
    else:
        lines.append("<li>%s: %s %d, %s %d</li>" % (
            _esc(words["sentences"]), _esc(words["old"]),
            result.old_sentence_count, _esc(words["new"]),
            result.new_sentence_count))
    lines.append("<li>%s: %s</li>" % (
        _esc(words["changes"]), _summary_counts(counts)[0]))
    if is_directory:
        lines.append("<li>%s: added %d, removed %d</li>" % (
            _esc(words["files"]), counts["files_added"],
            counts["files_removed"]))
    tag_parts = ["%s %d" % (tag, counts["tags"][tag])
                 for tag in ALL_TAGS if counts["tags"][tag]]
    lines.append("<li>%s: %s</li>" % (
        _esc(words["tags"]),
        _esc(" | ".join(tag_parts) if tag_parts else words["tags_none"])))
    lines.append("<li>%s: %d %s</li>" % (
        _esc(words["queue"]), len(payload["queue"]), words["queue_item"]))
    lines.append("</ul>")
    lines.append("</section>")
    lines.append("<section>")
    lines.append("<h2>%s</h2>" % _esc(words["queue"]))
    changes_by_seq = {change["seq"]: change for change in payload["changes"]}
    if payload["queue"]:
        for seq in payload["queue"]:
            lines.append(_item(changes_by_seq[seq], words))
    else:
        lines.append('<p class="empty">%s</p>' % _esc(words["empty_queue"]))
    lines.append("</section>")
    lines.append("<footer><p>%s</p></footer>" % _esc(_TRAILING_NOTE))
    lines.append("</body>")
    lines.append("</html>")
    return "\n".join(lines) + "\n"
