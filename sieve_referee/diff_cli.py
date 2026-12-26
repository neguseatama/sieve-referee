"""sieve_referee.diff_cli — 版の比較の観測の入口(sieve-referee-diff)

既存の sieve-referee コマンド(平らな CLI)は 1 バイトも変えない。この
モジュールは別のコマンドとして、同じ文書の 2 つの版(.txt・.md の UTF-8
テキストと、Word の .docx・ODT の .odt)を比べる。ディレクトリを渡した
ときは、同じ名前のファイルどうしを比べ、片方にだけあるファイルは件数
(files_added・files_removed)に出す。文書(.docx・.odt)は単一ファイルの
入力として受け、本文の段落を取り出して(.docx・.odt の取り出しの詳細は
sieve_referee.doc_input)から .md と同じ形で比べる。取り出さなかった
要素の種類は、通知の言葉(docx_skipped comments など)を標準出力に
1 行ずつ出す。

出力は決定論的(同じ入力で同じ出力)。--json-file の JSON はキーが昇順で、
文の本文は Referee の既存の出力と同じ流儀で載せる。標準出力の人間用
レポートは、件数と確認の順路(キュー)の各項目(通し番号・種類・タグ・旧と
新の文・細目・確認の状態)を出す。--html-file は、同じ内容を自己完結の
HTML 1 ファイル(外部の読み込みなし・script なし・スタイルはインライン)
で書き出す(sieve_referee.diff_html)。HTML の入力の名前は末尾のみ載せる。

テキストの入力は UTF-8 に限る(他の符号は「読めない」扱い。BOM だけは
受け入れる)。元のファイルは変更しない。出力先が既存のときは何もせず
終了コード 2 で止める。

終了コード: 0 成功(変更があっても 0)・2 誤り(入力が読めない・UTF-8 で
ない・文書として読めない・出力先が既存・語彙や確認の状態が不正・引数の
誤り)。
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import sieve_referee
from .diff_engine import (
    ALL_TAGS,
    DiffInputError,
    audit_entries_as_review,
    diff_documents,
    load_diff_audit_tags,
    load_diff_vocab_file,
    load_review_file,
)
from .diff_html import render_diff_html
from .doc_input import read_document_text

_INPUT_SUFFIXES = (".txt", ".md")

# 単一ファイルの入力として受け付ける文書の拡張子(ディレクトリの走査は
# 従来どおり .txt と .md に限る)。
_DOC_SUFFIXES = (".docx", ".odt")


def _read_bundle(path: Path, display: str,
                 ) -> Tuple[Dict[str, str], Dict[str, str], bool, Tuple[str, ...]]:
    """入力を (名前 -> 本文, 名前 -> sha256, ディレクトリか, 通知の行)
    で返す。

    ファイルは 1 件・ディレクトリは .txt と .md を名前の昇順で読む。
    大文字小文字を区別しないファイルシステムでも実際のつづりの一覧
    (os.listdir)で照合する。読めない・UTF-8 でない・文書として読めない
    入力は DiffInputError。通知の行は文書(.docx・.odt)の入力だけで、
    取り出さなかった要素の種類を DOC_SKIPPED_KINDS の宣言順で載せる。
    """
    if not path.exists():
        raise DiffInputError("input not found: %s" % display)
    if path.is_dir():
        documents: Dict[str, str] = {}
        shas: Dict[str, str] = {}
        names = sorted(
            name for name in os.listdir(path)
            if name.lower().endswith(_INPUT_SUFFIXES)
            and (path / name).is_file())
        for name in names:
            inner = path / name
            try:
                raw = inner.read_bytes()
            except OSError:
                raise DiffInputError("input is not readable: %s" % name)
            documents[name] = _decode_text(raw, name)
            shas[name] = _sha256_hex(raw)
        return documents, shas, True, ()
    if not path.is_file():
        raise DiffInputError("input is not a regular file: %s" % display)
    try:
        raw = path.read_bytes()
    except OSError:
        raise DiffInputError("input is not readable: %s" % display)
    suffix = path.suffix.lower()
    if suffix in _DOC_SUFFIXES:
        text, notices = read_document_text(raw, display, suffix)
    else:
        text = _decode_text(raw, display)
        notices = ()
    name = path.name
    return {name: text}, {name: _sha256_hex(raw)}, False, notices


def _decode_text(raw: bytes, display: str) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DiffInputError("input is not valid UTF-8: %s" % display)


def _sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _join_or_none(values: List[str]) -> str:
    return ", ".join(values) if values else "(none)"


def _format_item(change: Dict) -> List[str]:
    lines: List[str] = []
    file_prefix = "%s " % change["file"] if "file" in change else ""
    tags = "|".join(change["tags"]) if change["tags"] else "(none)"
    lines.append("[%d] %s%s tags=%s status=%s" % (
        change["seq"], file_prefix, change["kind"], tags, change["status"]))
    if change["old"]:
        old = change["old"]
        lines.append("    old [%d:%d] %s: %s" % (
            old["start"], old["end"], old["sentence_sha256"][:16],
            old["text"].strip()))
    if change["new"]:
        new = change["new"]
        lines.append("    new [%d:%d] %s: %s" % (
            new["start"], new["end"], new["sentence_sha256"][:16],
            new["text"].strip()))
    for tag, pair in change["details"].items():
        if "removed" in pair:
            lines.append("    %s removed: %s / added: %s" % (
                tag, _join_or_none(pair["removed"]),
                _join_or_none(pair["added"])))
        else:
            flat = "; ".join("%s: %s" % (key, value)
                             for key, value in sorted(pair.items()))
            lines.append("    %s %s" % (tag, flat))
    return lines


def format_diff_report(result, old_display: str, new_display: str,
                       old_notices: Tuple[str, ...] = (),
                       new_notices: Tuple[str, ...] = ()) -> str:
    """人間用のレポート(標準出力)。件数と、キューの各項目を出す。

    old_notices / new_notices は、文書入力で取り出さなかった要素の種類の
    通知の行(docx_skipped comments など)。入力の行の直後に載せる。
    """
    payload = result.payload
    counts = payload["counts"]
    is_directory = isinstance(payload["old_sha256"], dict)
    lines: List[str] = []
    lines.append("=== Version Diff (版の比較の観測) ===")
    lines.append("lang: %s" % payload["lang"])
    if is_directory:
        lines.append("old: %s (%d file(s))" % (old_display,
                                               len(payload["old_sha256"])))
        lines.append("new: %s (%d file(s))" % (new_display,
                                               len(payload["new_sha256"])))
    else:
        lines.append("old: %s sha256: %s" % (old_display,
                                             payload["old_sha256"]))
        lines.extend(old_notices)
        lines.append("new: %s sha256: %s" % (new_display,
                                             payload["new_sha256"]))
        lines.extend(new_notices)
    lines.append("sentences: old %d, new %d" % (
        result.old_sentence_count, result.new_sentence_count))
    lines.append("changes: replaced %d, added %d, removed %d, moved %d, "
                 "unchanged %d" % (
        counts["replaced"], counts["added"], counts["removed"],
        counts["moved"], counts["unchanged"]))
    if is_directory:
        lines.append("files: added %d, removed %d" % (
            counts["files_added"], counts["files_removed"]))
    tag_parts = ["%s %d" % (tag, counts["tags"][tag])
                 for tag in ALL_TAGS if counts["tags"][tag]]
    lines.append("tags: %s" % (" | ".join(tag_parts) if tag_parts else "(none)"))
    lines.append("queue: %d item(s)" % len(payload["queue"]))
    lines.append("---")
    changes_by_seq = {change["seq"]: change for change in payload["changes"]}
    for seq in payload["queue"]:
        lines.extend(_format_item(changes_by_seq[seq]))
    lines.append("---")
    lines.append("タグのない変更も出力されます(タグがないことは、"
                 "変化がないことではありません)。")
    return "\n".join(lines)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass  # 埋め込み先の非コンソール stream には reconfigure が無い
    parser = argparse.ArgumentParser(
        prog="sieve-referee-diff",
        description="Deterministic sentence-level observation diff "
                    "between two versions of a document (no AI, no "
                    "judgment: tags only)")
    parser.add_argument("old", type=str,
                        help="旧の版(.txt・.md のテキスト、.docx・.odt の"
                             "文書、またはディレクトリ)")
    parser.add_argument("new", type=str,
                        help="新の版(.txt・.md のテキスト、.docx・.odt の"
                             "文書、またはディレクトリ)")
    parser.add_argument("--lang", type=str, default="auto",
                        choices=("ja", "en", "auto"),
                        help="言語プロファイル(ja | en | auto)。既定は auto"
                             "(かな文字の比率で決定論的に解決)")
    parser.add_argument("--json-file", type=str, default=None,
                        help="結果を JSON で書き出す(キーは昇順・決定的・"
                             "文の本文つき)。出力先が既存のときは終了コード 2")
    parser.add_argument("--html-file", type=str, default=None,
                        help="結果を自己完結の HTML 1 ファイルで書き出す"
                             "(外部の読み込みなし・スタイルはインライン・"
                             "決定的)。出力先が既存のときは終了コード 2")
    parser.add_argument("--only", action="append", default=None,
                        choices=ALL_TAGS, metavar="TAG",
                        help="指定したタグを持つ変更だけを出す(複数回指定可)")
    parser.add_argument("--order", type=str, default="position",
                        choices=("position", "density"),
                        help="キューの順序(position=新の文書の位置順・"
                             "density=タグの数の多い順)。既定は position")
    parser.add_argument("--review", type=str, default=None,
                        help="確認の状態ファイル(JSON: sentence_sha256 -> "
                             "{status, note})。新の文のハッシュが旧の版で "
                             "checked だった文は checked を引き継ぐ")
    parser.add_argument("--review-out", type=str, default=None,
                        help="新の版の確認の状態を書き出す(次の版の比較で "
                             "--review に渡せる)。出力先が既存のときは"
                             "終了コード 2")
    parser.add_argument("--audit-tags", type=str, default=None,
                        help="既存の確認の記録ファイル(JSON: backing/scope)。"
                             "記録に現れる文は checked として引き継ぐ")
    parser.add_argument("--polarity-vocab", type=str, default=None,
                        help="否定の語彙ファイル(1 行 1 パターン)。未指定時は"
                             "既定語彙 v1")
    parser.add_argument("--audit-vocab", type=str, default=None,
                        help="全称語彙ファイル(1 行 1 パターン)。未指定時は"
                             "既定語彙 v1")
    args = parser.parse_args(argv)

    for target in (args.json_file, args.review_out, args.html_file):
        if target and Path(target).exists():
            print("Error: output file already exists: %s" % target,
                  file=sys.stderr)
            return 2

    old_path = Path(args.old)
    new_path = Path(args.new)
    try:
        old_documents, old_shas, old_is_dir, old_notices = _read_bundle(
            old_path, args.old)
        new_documents, new_shas, new_is_dir, new_notices = _read_bundle(
            new_path, args.new)
        if old_is_dir != new_is_dir:
            raise DiffInputError(
                "inputs must both be files or both be directories")
        if not old_documents and not new_documents:
            raise DiffInputError(
                "no comparable .txt or .md files in the input directories")
        quantifier_vocab = (load_diff_vocab_file(args.audit_vocab)
                            if args.audit_vocab else None)
        polarity_vocab = (load_diff_vocab_file(args.polarity_vocab)
                          if args.polarity_vocab else None)
        review_entries = (load_review_file(args.review)
                          if args.review else None)
        audit_entries = (audit_entries_as_review(
            load_diff_audit_tags(args.audit_tags))
            if args.audit_tags else None)
        result = diff_documents(
            old_documents, new_documents,
            lang=args.lang,
            directory_mode=old_is_dir,
            quantifier_vocab=quantifier_vocab,
            polarity_vocab=polarity_vocab,
            review_entries=review_entries,
            audit_entries=audit_entries,
            order=args.order,
            only_tags=tuple(args.only) if args.only else None,
            old_sha256=(old_shas if old_is_dir else list(old_shas.values())[0]),
            new_sha256=(new_shas if new_is_dir else list(new_shas.values())[0]),
            version=sieve_referee.__version__)
    except DiffInputError as e:
        print("Error: %s" % e, file=sys.stderr)
        return 2

    if args.json_file:
        json_path = Path(args.json_file)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(result.payload, ensure_ascii=False, indent=2,
                       sort_keys=True),
            encoding="utf-8")
        print("JSON report saved to: %s" % args.json_file)
    if args.review_out:
        review_path = Path(args.review_out)
        review_path.parent.mkdir(parents=True, exist_ok=True)
        review_path.write_text(
            json.dumps(result.review_out, ensure_ascii=False, indent=2,
                       sort_keys=True),
            encoding="utf-8")
        print("Review state saved to: %s" % args.review_out)
    if args.html_file:
        html_path = Path(args.html_file)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        # newline="\n": 生成物の改行を全 OS で LF に固定する。
        with open(html_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(render_diff_html(
                result, Path(args.old).name, Path(args.new).name,
                old_notices, new_notices))
        print("HTML report saved to: %s" % args.html_file)
    print(format_diff_report(result, args.old, args.new,
                             old_notices, new_notices))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
