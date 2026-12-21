"""sieve_referee.diff_engine — 版の比較の観測レーン(Version Diff)

同じ文書の 2 つの版(旧・新)を文単位で対応づけ、変わった文に観測のタグ
(閉じた語彙)を付け、確認の順路(キュー)を組み立てる。機械学習・モデルは
使わない。浮動小数点も使わない(2-gram の Dice 係数は Fraction の厳密な
有理数)。同じ入力に対して同じ出力を返す。

- タグは事実の観測で、判定ではない。「危険だ」「意味が変わった」とは
  言わず、何が変わったかの事実(数値・日付・否定の偶奇・全称と強意の語・
  出典・括弧書き・見出し)だけを機械で確かめて付ける。
- NORMALIZATION_ONLY は「正規化(NFKC・空白圧縮)の後に完全一致する」という
  機械で確かめられる事実であり、このタグを持つ対に他のタグは付かない。
- タグが 1 つも付かない REPLACED もそのまま出力する(タグがないことは、
  変化がないことではない)。
- MOVED(位置だけが変わった文)は差分として扱わず、件数だけを出す。

対応づけの順路(決定論的・固定):
  1. 両版を split_sentences で文に分け、sentence_sha256 を出す。
  2. ハッシュ列の最長共通部分列(difflib.SequenceMatcher・autojunk なし)で
     一致した文を対応づける(変更なし)。
  3. 残りから同じハッシュの文を MOVED(移動)として対応づける。
  4. 残りから、正規化の後に完全一致する対を REPLACED(NORMALIZATION_ONLY)
     として対応づける(旧の位置の若い順・次に新の位置の若い順)。
  5. 残りを、正規化後の文字 2-gram の Dice 係数が DICE_THRESHOLD 以上の対
     として貪欲に対応づける(係数が大きい順・同点は旧の位置の若い順・
     次に新の位置の若い順)。
  6. 残りは REMOVED(旧にだけある文)・ADDED(新にだけある文)。

数値・日付・否定・全称・出典・括弧書きのタグは、正規化をかけた文どうしで
判定する(全角数字を半角にしただけの対に NUMBER_CHANGED を付けないため)。
細目(removed・added)の表記は正規化後のものを出す。
"""
import difflib
import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .quantifier_audit import (
    DEFAULT_MODIFIER_VOCAB,
    DEFAULT_MODIFIER_VOCAB_EN,
    DEFAULT_VOCAB,
    DEFAULT_VOCAB_EN,
    TagFileError,
    _ascii_lower,
    _EN_WORD_CHARS,
    _find_boundary_hits,
    load_tags_file,
    load_vocab_file,
    split_sentences,
    _validate_sha256_key,
)

# resolve_audit_lang は使うときだけ読み込む(遅延 import)。パッケージの
# import 時に cli を読まないことが目的である(-m sieve_referee.cli が
# sys.modules の警告を出さないようにする)。言語の自動判定の挙動は
# 監査レーンと 1 つに保たれる。

KIND_REPLACED = "REPLACED"
KIND_ADDED = "ADDED"
KIND_REMOVED = "REMOVED"
KIND_MOVED = "MOVED"

TAG_NUMBER_CHANGED = "NUMBER_CHANGED"
TAG_DATE_CHANGED = "DATE_CHANGED"
TAG_POLARITY_FLIPPED = "POLARITY_FLIPPED"
TAG_QUANTIFIER_CHANGED = "QUANTIFIER_CHANGED"
TAG_CITATION_CHANGED = "CITATION_CHANGED"
TAG_PARENTHETICAL_CHANGED = "PARENTHETICAL_CHANGED"
TAG_HEADING_CHANGED = "HEADING_CHANGED"
TAG_NORMALIZATION_ONLY = "NORMALIZATION_ONLY"
TAG_ADDED_SENTENCE = "ADDED_SENTENCE"
TAG_REMOVED_SENTENCE = "REMOVED_SENTENCE"

# 観測タグの閉じた語彙(宣言順)。changes の tags 配列もこの順に並べる。
ALL_TAGS = (
    TAG_NUMBER_CHANGED,
    TAG_DATE_CHANGED,
    TAG_POLARITY_FLIPPED,
    TAG_QUANTIFIER_CHANGED,
    TAG_CITATION_CHANGED,
    TAG_PARENTHETICAL_CHANGED,
    TAG_HEADING_CHANGED,
    TAG_NORMALIZATION_ONLY,
    TAG_ADDED_SENTENCE,
    TAG_REMOVED_SENTENCE,
)

# 対応づけの下限: 正規化後の文字 2-gram に対する Dice 係数(厳密な有理数)
# がこの値以上の旧・新の対だけを REPLACED(変更)として対応づける。
DICE_THRESHOLD = Fraction(1, 2)

# 単位語彙 v1(閉じた一覧)。数値の直後にこの順(長い語を先)で続くときは、
# 数値と併せて 1 つの値(例: 30%・120万円・3割)として照合する。
# 年・月・日は日付語彙が担当するため単位に含めない。
_NUMBER_UNIT_RE = re.compile(r"(?:万|億)?(?:円|人|件)|kg|km|cm|mm|割|%|m")

# 数値(半角・全角の数字・桁区切り・小数)。全角は NFKC 正規化で半角になる。
_NUMBER_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")

# 日付語彙 v1(閉じた一覧)。長い形を先に照合する(2025年3月5日 を
# 2025年 と 3月5日 に分けない)。
_DATE_RE = re.compile(
    r"\d{4}年(?:\d{1,2}月)?(?:\d{1,2}日)?|\d{1,2}月\d{1,2}日"
    r"|\d{4}-\d{1,2}-\d{1,2}|\d{4}/\d{1,2}/\d{1,2}")

# 否定語彙 v1(ja は部分文字列の最長一致・重なりなし。ず・ぬは助動詞の
# 位置だけを数える。en は語境界一致・n't は縮約の接尾として照合)。
POLARITY_VOCAB_JA = ("ない", "ません", "なかった", "ず", "ぬ", "できな", "ではな")
POLARITY_VOCAB_EN = ("cannot", "never", "not", "n't", "no")

# ず・ぬの直後にかなが続くとき、助動詞の用法とみなす続り字(閉じた一覧)。
_SINGLE_NEGATION_FOLLOWS = {"ず": ("に",), "ぬ": ("に", "ま")}

_CITATION_URL_RE = re.compile(r"https?://[^\s()「」。、！？]+")
_CITATION_REF_RE = re.compile(r"\[\d+\]")
_ANNOTATION_MARK = "※"
_PAREN_RE = re.compile(r"\([^()]*\)")
_HEADING_RE = re.compile(r"#{1,6}(\s|$)")
_HEADING_MARKS_RE = re.compile(r"^#{1,6}\s*")
_WHITESPACE_RUN_RE = re.compile(r"[ \t\r\n\f\v\u3000\u00a0]+")

REVIEW_STATUS_PENDING = "pending"
REVIEW_STATUS_CHECKED = "checked"
_VALID_REVIEW_STATUS = (REVIEW_STATUS_PENDING, REVIEW_STATUS_CHECKED)


class DiffInputError(ValueError):
    """diff レーンへの入力(語彙・確認の状態)が不正であることを表す。

    CLI は終了コード 2 で扱う。
    """


# ---------------------------------------------------------------------------
# 正規化と文の準備
# ---------------------------------------------------------------------------

def normalize_sentence(text: str) -> str:
    """1 文の正規形。NFKC・空白類(半角・全角・改行・タブ・NBSP)の連続を
    半角空白 1 つへ・前後の空白を除く。ゼロ幅文字は取り除かない。"""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _WHITESPACE_RUN_RE.sub(" ", normalized)
    return normalized.strip()


def sentence_sha256(raw_sentence_text: str) -> str:
    """前後の空白を除いた本文の UTF-8 SHA-256(監査レーンと同じ流儀)。"""
    canonical = raw_sentence_text.strip()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _sentence_records(text: str, lang: str) -> List[Dict]:
    records: List[Dict] = []
    for index, sent in enumerate(split_sentences(text, lang)):
        records.append({
            "index": index,
            "start": sent["start"],
            "end": sent["end"],
            "text": sent["text"],
            "sha256": sentence_sha256(sent["text"]),
            "normalized": normalize_sentence(sent["text"]),
        })
    return records


def _is_heading(record: Dict) -> bool:
    """markdown ATX 見出しの行(risk_index と同じ # 1-6 個 + 空白/行末)。"""
    return bool(_HEADING_RE.match(record["text"].strip()))


def _heading_body(record: Dict) -> str:
    stripped = record["text"].strip()
    return _HEADING_MARKS_RE.sub("", stripped, count=1).strip()


def _count_sentences_under(records: List[Dict], record: Dict) -> int:
    """新の文書で、その見出しの配下(次の見出しの行まで)の文の数。"""
    total = 0
    for other in records:
        if other["index"] <= record["index"]:
            continue
        if _is_heading(other):
            break
        total += 1
    return total


# ---------------------------------------------------------------------------
# 値の収集(すべて正規化後の文に対する決定論的な走査)
# ---------------------------------------------------------------------------

def _ordered_tokens(matches: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    matches.sort(key=lambda item: item[0])
    return matches


def _collect_numbers(norm: str) -> List[Tuple[int, str]]:
    """値(数値+直後の単位)の列。細目は正規化後の表記で出す。"""
    tokens: List[Tuple[int, str]] = []
    for match in _NUMBER_RE.finditer(norm):
        unit = ""
        unit_match = _NUMBER_UNIT_RE.match(norm, match.end())
        if unit_match:
            unit = unit_match.group(0)
        tokens.append((match.start(), match.group(0) + unit))
    return _ordered_tokens(tokens)


def _collect_dates(norm: str) -> List[Tuple[int, str]]:
    return _ordered_tokens(
        [(m.start(), m.group(0)) for m in _DATE_RE.finditer(norm)])


def _collect_citations(norm: str) -> List[Tuple[int, str]]:
    """URL・番号の参照・注釈の記号の列(出現位置順)。"""
    tokens: List[Tuple[int, str]] = []
    for match in _CITATION_URL_RE.finditer(norm):
        tokens.append((match.start(), match.group(0)))
    for match in _CITATION_REF_RE.finditer(norm):
        tokens.append((match.start(), match.group(0)))
    index = norm.find(_ANNOTATION_MARK)
    while index != -1:
        tokens.append((index, _ANNOTATION_MARK))
        index = norm.find(_ANNOTATION_MARK, index + 1)
    if norm.startswith("*"):
        tokens.append((0, "*"))
    return _ordered_tokens(tokens)


def _collect_parentheticals(norm: str) -> List[Tuple[int, str]]:
    """括弧書き(入子は最も内側の対・complete な (...) だけ)の列。"""
    return _ordered_tokens(
        [(m.start(), m.group(0)) for m in _PAREN_RE.finditer(norm)])


def _multiset_token_diff(old_items: List[Tuple[int, str]],
                         new_items: List[Tuple[int, str]],
                         ) -> Tuple[List[str], List[str]]:
    """出現(多重集合)の差分。removed は旧の文での出現順・added は新の文
    での出現順。同じ表記の余分な出現も 1 回ずつ数える。"""
    old_counts = Counter(token for _pos, token in old_items)
    new_counts = Counter(token for _pos, token in new_items)
    removed_surplus = old_counts - new_counts
    added_surplus = new_counts - old_counts
    removed: List[str] = []
    used_removed: Counter = Counter()
    for _pos, token in old_items:
        if removed_surplus.get(token, 0) - used_removed[token] > 0:
            used_removed[token] += 1
            removed.append(token)
    added: List[str] = []
    used_added: Counter = Counter()
    for _pos, token in new_items:
        if added_surplus.get(token, 0) - used_added[token] > 0:
            used_added[token] += 1
            added.append(token)
    return removed, added


def _details_pair(removed: List[str], added: List[str]) -> Optional[Dict]:
    if not removed and not added:
        return None
    return {"removed": removed, "added": added}


# ---------------------------------------------------------------------------
# 否定(偶奇)と全称・強意の語
# ---------------------------------------------------------------------------

def _is_hiragana(ch: str) -> bool:
    return "ぁ" <= ch <= "ゖ"


def _count_polarity_ja(norm: str, vocab: Tuple[str, ...]) -> int:
    """否定語彙の出現数。最長一致・重なりなし。ず・ぬは直前がかな
    (動詞の未然形に接続)で、直後にかなが続かないとき、または閉じた
    一覧の続り字(ずに・ぬに・ぬまま)のときだけ数える。"""
    singles = [ch for ch in ("ず", "ぬ") if ch in vocab]
    patterns = sorted((p for p in vocab if p not in ("ず", "ぬ") and p),
                      key=len, reverse=True)
    count = 0
    i = 0
    n = len(norm)
    while i < n:
        matched_end = 0
        for pattern in patterns:
            if norm.startswith(pattern, i):
                matched_end = i + len(pattern)
                break
        if matched_end:
            count += 1
            i = matched_end
            continue
        ch = norm[i]
        if ch in singles and i > 0 and _is_hiragana(norm[i - 1]):
            follows = norm[i + 1] if i + 1 < n else ""
            allowed = _SINGLE_NEGATION_FOLLOWS.get(ch, ())
            if not follows or not _is_hiragana(follows) or follows in allowed:
                count += 1
        i += 1
    return count


def _word_bounded(text: str, start: int, end: int) -> bool:
    before_ok = start == 0 or text[start - 1] not in _EN_WORD_CHARS
    after_ok = end >= len(text) or text[end] not in _EN_WORD_CHARS
    return before_ok and after_ok


def _count_polarity_en(norm: str, vocab: Tuple[str, ...]) -> int:
    """否定語彙の出現数(en)。語境界一致・長い語を先・重なりなし。
    n't は縮約の接尾(直前が語の文字)として照合する。"""
    lowered = _ascii_lower(norm)
    word_patterns = sorted((p for p in vocab if p != "n't" and p),
                           key=len, reverse=True)
    count = 0
    i = 0
    n = len(lowered)
    while i < n:
        matched_end = 0
        for pattern in word_patterns:
            end = i + len(pattern)
            if lowered.startswith(pattern, i) and _word_bounded(lowered, i, end):
                matched_end = end
                break
        if not matched_end and "n't" in vocab \
                and lowered.startswith("n't", i) and i > 0 \
                and lowered[i - 1] in _EN_WORD_CHARS:
            matched_end = i + 3
        if matched_end:
            count += 1
            i = matched_end
        else:
            i += 1
    return count


def _count_polarity(norm: str, vocab: Tuple[str, ...], lang: str) -> int:
    if lang == "en":
        return _count_polarity_en(norm, vocab)
    return _count_polarity_ja(norm, vocab)


def _count_substring(norm: str, pattern: str) -> int:
    count = 0
    pos = norm.find(pattern)
    while pos != -1:
        count += 1
        pos = norm.find(pattern, pos + 1)
    return count


def _quantifier_counts(norm: str, quantifier_vocab: Tuple[str, ...],
                       modifier_vocab: Tuple[str, ...], lang: str) -> Counter:
    """全称・強意の語彙の出現数(ja は部分文字列・en は語境界)。"""
    counts: Counter = Counter()
    for pattern in dict.fromkeys(list(quantifier_vocab) + list(modifier_vocab)):
        if not pattern:
            continue
        if lang == "en":
            counts[pattern] = len(_find_boundary_hits(_ascii_lower(norm),
                                                      _ascii_lower(pattern)))
        else:
            counts[pattern] = _count_substring(norm, pattern)
    return counts


def _quantifier_details(old_counts: Counter, new_counts: Counter,
                        quantifier_vocab: Tuple[str, ...],
                        modifier_vocab: Tuple[str, ...],
                        ) -> Optional[Dict]:
    """added・removed を語彙宣言順(全称の語彙・次に強意の語彙)で出す。"""
    order = list(dict.fromkeys(list(quantifier_vocab) + list(modifier_vocab)))
    removed: List[str] = []
    added: List[str] = []
    for pattern in order:
        delta = new_counts.get(pattern, 0) - old_counts.get(pattern, 0)
        if delta > 0:
            added.extend([pattern] * delta)
        elif delta < 0:
            removed.extend([pattern] * (-delta))
    return _details_pair(removed, added)


# ---------------------------------------------------------------------------
# REPLACED の対へのタグ付け(閉じた語彙)
# ---------------------------------------------------------------------------

def _replacement_tags(old_record: Dict, new_record: Dict,
                      new_records: List[Dict], lang: str,
                      quantifier_vocab: Tuple[str, ...],
                      modifier_vocab: Tuple[str, ...],
                      polarity_vocab: Tuple[str, ...],
                      ) -> Tuple[List[str], Dict[str, Dict]]:
    """正規化後の文どうしで、変わった事実を閉じた語彙のタグにする。

    タグは ALL_TAGS の宣言順に付ける。どのタグも付かないこともある
    (タグがないことは、変化がないことではない)。
    """
    old_norm = old_record["normalized"]
    new_norm = new_record["normalized"]
    if old_norm == new_norm:
        return [TAG_NORMALIZATION_ONLY], {}
    tags: List[str] = []
    details: Dict[str, Dict] = {}

    removed, added = _multiset_token_diff(_collect_numbers(old_norm),
                                          _collect_numbers(new_norm))
    pair = _details_pair(removed, added)
    if pair:
        tags.append(TAG_NUMBER_CHANGED)
        details[TAG_NUMBER_CHANGED] = pair

    removed, added = _multiset_token_diff(_collect_dates(old_norm),
                                          _collect_dates(new_norm))
    pair = _details_pair(removed, added)
    if pair:
        tags.append(TAG_DATE_CHANGED)
        details[TAG_DATE_CHANGED] = pair

    old_marks = _count_polarity(old_norm, polarity_vocab, lang)
    new_marks = _count_polarity(new_norm, polarity_vocab, lang)
    if old_marks % 2 != new_marks % 2:
        tags.append(TAG_POLARITY_FLIPPED)

    pair = _quantifier_details(
        _quantifier_counts(old_norm, quantifier_vocab, modifier_vocab, lang),
        _quantifier_counts(new_norm, quantifier_vocab, modifier_vocab, lang),
        quantifier_vocab, modifier_vocab)
    if pair:
        tags.append(TAG_QUANTIFIER_CHANGED)
        details[TAG_QUANTIFIER_CHANGED] = pair

    removed, added = _multiset_token_diff(_collect_citations(old_norm),
                                          _collect_citations(new_norm))
    pair = _details_pair(removed, added)
    if pair:
        tags.append(TAG_CITATION_CHANGED)
        details[TAG_CITATION_CHANGED] = pair

    removed, added = _multiset_token_diff(_collect_parentheticals(old_norm),
                                          _collect_parentheticals(new_norm))
    pair = _details_pair(removed, added)
    if pair:
        tags.append(TAG_PARENTHETICAL_CHANGED)
        details[TAG_PARENTHETICAL_CHANGED] = pair

    if _is_heading(old_record) and _is_heading(new_record) \
            and _heading_body(old_record) != _heading_body(new_record):
        tags.append(TAG_HEADING_CHANGED)
        details[TAG_HEADING_CHANGED] = {
            "new_sentences_under": _count_sentences_under(new_records,
                                                          new_record),
        }
    return tags, details


# ---------------------------------------------------------------------------
# 対応づけ
# ---------------------------------------------------------------------------

def _bigrams(norm: str) -> Counter:
    return Counter(norm[i:i + 2] for i in range(len(norm) - 1))


def _dice(old_grams: Counter, new_grams: Counter) -> Fraction:
    """文字 2-gram の Dice 係数(厳密な有理数・多重集合)。"""
    common = sum((old_grams & new_grams).values())
    denom = sum(old_grams.values()) + sum(new_grams.values())
    if denom == 0:
        return Fraction(0)
    return Fraction(2 * common, denom)


def _align(old_records: List[Dict], new_records: List[Dict],
           ) -> Tuple[List[Tuple[Dict, Dict]],           # 変更なし
                      List[Tuple[Dict, Dict]],           # MOVED
                      List[Tuple[Dict, Dict, List[str], Dict]],  # REPLACED
                      List[Dict], List[Dict]]:           # REMOVED, ADDED
    old_hashes = [r["sha256"] for r in old_records]
    new_hashes = [r["sha256"] for r in new_records]
    matcher = difflib.SequenceMatcher(None, old_hashes, new_hashes,
                                      autojunk=False)
    unchanged: List[Tuple[Dict, Dict]] = []
    matched_old: set = set()
    matched_new: set = set()
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            a, b = block.a + k, block.b + k
            unchanged.append((old_records[a], new_records[b]))
            matched_old.add(a)
            matched_new.add(b)

    old_rest = [r for r in old_records if r["index"] not in matched_old]
    new_rest = [r for r in new_records if r["index"] not in matched_new]

    moved: List[Tuple[Dict, Dict]] = []
    old_by_hash: Dict[str, List[Dict]] = {}
    new_by_hash: Dict[str, List[Dict]] = {}
    for record in old_rest:
        old_by_hash.setdefault(record["sha256"], []).append(record)
    for record in new_rest:
        new_by_hash.setdefault(record["sha256"], []).append(record)
    moved_old: set = set()
    moved_new: set = set()
    for hash_value in sorted(set(old_by_hash) & set(new_by_hash)):
        olds = old_by_hash[hash_value]
        news = new_by_hash[hash_value]
        for k in range(min(len(olds), len(news))):
            moved.append((olds[k], news[k]))
            moved_old.add(olds[k]["index"])
            moved_new.add(news[k]["index"])

    old_rest = [r for r in old_rest if r["index"] not in moved_old]
    new_rest = [r for r in new_rest if r["index"] not in moved_new]

    replaced: List[Tuple[Dict, Dict, List[str], Dict]] = []
    used_old: set = set()
    used_new: set = set()

    # 正規化後に完全一致する対(旧の位置の若い順・次に新の位置の若い順)。
    new_by_norm: Dict[str, List[Dict]] = {}
    for record in new_rest:
        new_by_norm.setdefault(record["normalized"], []).append(record)
    for old_record in old_rest:
        bucket = new_by_norm.get(old_record["normalized"])
        if not bucket:
            continue
        new_record = bucket.pop(0)
        used_old.add(old_record["index"])
        used_new.add(new_record["index"])
        replaced.append((old_record, new_record,
                         [TAG_NORMALIZATION_ONLY], {}))

    # 正規化後の 2-gram の Dice 係数による貪欲な対応づけ(係数が大きい順・
    # 同点は旧の位置の若い順・次に新の位置の若い順)。
    candidates: List[Tuple[Fraction, int, int, Dict, Dict]] = []
    for old_record in old_rest:
        if old_record["index"] in used_old:
            continue
        old_grams = _bigrams(old_record["normalized"])
        for new_record in new_rest:
            if new_record["index"] in used_new:
                continue
            coeff = _dice(old_grams, _bigrams(new_record["normalized"]))
            if coeff >= DICE_THRESHOLD:
                candidates.append((coeff, old_record["index"],
                                   new_record["index"], old_record,
                                   new_record))
    candidates.sort(key=lambda c: (-c[0], c[1], c[2]))
    for _coeff, _oi, ni, old_record, new_record in candidates:
        if old_record["index"] in used_old or ni in used_new:
            continue
        used_old.add(old_record["index"])
        used_new.add(ni)
        # タグは diff_documents で(言語・語彙の文脈が要るため)付ける。
        replaced.append((old_record, new_record, [], {}))

    removed_rest = [r for r in old_rest if r["index"] not in used_old]
    added_rest = [r for r in new_rest if r["index"] not in used_new]
    return unchanged, moved, replaced, removed_rest, added_rest


# ---------------------------------------------------------------------------
# 確認の状態(引き継ぎ)
# ---------------------------------------------------------------------------

def load_review_file(path: str) -> Dict[str, Dict[str, Optional[str]]]:
    """確認の状態ファイル(JSON: sentence_sha256 -> {status, note})を読む。

    status は pending か checked の 2 つだけ。note は利用者だけが書く
    (エンジンは書かず、引き継ぐだけ)。不正な形式は DiffInputError。
    """
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise DiffInputError("review file not found: %s" % path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise DiffInputError("review file is not valid JSON: %s" % e)
    if not isinstance(raw, dict):
        raise DiffInputError(
            "review file must be a JSON object keyed by sentence_sha256")
    entries: Dict[str, Dict[str, Optional[str]]] = {}
    for key, value in raw.items():
        norm_key = _validate_sha256_key(key)
        entries[norm_key] = _normalize_review_value(value, norm_key)
    return entries


def _normalize_review_value(value, norm_key: str) -> Dict[str, Optional[str]]:
    if isinstance(value, str):
        if value in _VALID_REVIEW_STATUS:
            return {"status": value, "note": None}
        raise DiffInputError(
            "review status must be pending or checked: key=%s" % norm_key)
    if isinstance(value, dict):
        status = value.get("status")
        if status not in _VALID_REVIEW_STATUS:
            raise DiffInputError(
                "review status must be pending or checked: key=%s" % norm_key)
        note = value.get("note")
        if note is not None and not isinstance(note, str):
            raise DiffInputError(
                "review note must be a string: key=%s" % norm_key)
        return {"status": status, "note": note}
    raise DiffInputError(
        "review value must be a string or an object: key=%s" % norm_key)


def audit_entries_as_review(tags: Dict[str, Dict[str, Optional[str]]],
                            ) -> Dict[str, Dict[str, Optional[str]]]:
    """既存の確認の記録(backing/scope)を確認の状態と同じ考え方で受ける。

    読み込みは --audit-tags と同じ(load_tags_file・形式は変えない)。
    記録に現れる文は、利用者が裏づけを指定済みとして checked になる。
    """
    return {key: {"status": REVIEW_STATUS_CHECKED, "note": None}
            for key in tags}


def _as_review_entry(entry):
    """確認の状態の 2 つの形(状態つき・監査の記録)を 1 つの形に整える。"""
    if entry is None or "status" in entry:
        return entry
    return {"status": REVIEW_STATUS_CHECKED, "note": None}


def _merged_entry(record_sha: str,
                  review_entries: Optional[Dict],
                  audit_entries: Optional[Dict]) -> Optional[Dict]:
    """2 つの確認の記録を 1 つの状態にまとめる。checked がどちらかに
    あれば checked を採用し、そのとき note があれば引き継ぐ。"""
    candidates = []
    for entries in (review_entries, audit_entries):
        if entries and record_sha in entries:
            candidates.append(_as_review_entry(entries[record_sha]))
    for entry in candidates:
        if entry["status"] == REVIEW_STATUS_CHECKED:
            return entry
    for entry in candidates:
        return entry
    return None


def _change_status(record_sha: str,
                   review_entries: Optional[Dict],
                   audit_entries: Optional[Dict]) -> str:
    entry = _merged_entry(record_sha, review_entries, audit_entries)
    if entry is not None and entry["status"] == REVIEW_STATUS_CHECKED:
        return REVIEW_STATUS_CHECKED
    return REVIEW_STATUS_PENDING


def build_review_state(new_records_by_file: Dict[str, List[Dict]],
                       review_entries: Optional[Dict],
                       audit_entries: Optional[Dict],
                       ) -> Dict[str, Dict[str, str]]:
    """新の版の確認の状態を書き出す形に組み立てる(次の版の比較で渡せる)。

    新の文書の各文について、同じハッシュが確認の記録に現れればその状態を
    引き継ぎ(checked・note は引き継ぐだけ)、現れなければ pending。同じ
    ハッシュが複数のファイルに現れるときは 1 つの登録にまとめる。
    """
    state: Dict[str, Dict[str, str]] = {}
    for _name in sorted(new_records_by_file):
        for record in new_records_by_file[_name]:
            sha = record["sha256"]
            if sha in state:
                continue
            entry = _merged_entry(sha, review_entries, audit_entries)
            if entry is not None:
                item = {"status": entry["status"]}
                if entry.get("note"):
                    item["note"] = entry["note"]
                state[sha] = item
            else:
                state[sha] = {"status": REVIEW_STATUS_PENDING}
    return state


# ---------------------------------------------------------------------------
# キューと出力の組み立て
# ---------------------------------------------------------------------------

_KIND_ORDER = {KIND_REPLACED: 0, KIND_ADDED: 1, KIND_REMOVED: 2}


def _queue_sort_key(change: Dict) -> Tuple:
    """--order position の順序。ディレクトリ入力ではファイル名が先。
    REMOVED は旧の位置に最も近い新の位置に置く。見出しの変更は、その
    配下より前に並ぶ(位置は文の始点なので自然に前になる)。"""
    return (change["_file_sort"],
            change["_position"],
            _KIND_ORDER[change["kind"]],
            change["old"]["start"] if change["old"] else -1,
            change["new"]["start"] if change["new"] else -1)


def _density_sort_key(change: Dict) -> Tuple:
    """--order density の順序。付いたタグの数の多い順・同数は位置順。"""
    return (-len(change["tags"]),) + _queue_sort_key(change)


def _removed_anchor(old_record: Dict, old_records: List[Dict],
                    old_to_new: Dict[int, Tuple[int, int]]) -> int:
    """REMOVED の文を新の文書の座標へ置く位置(決定論的)。

    自身より後で一致した文のうち最も近い文の新での始点を借りる。
    後方に一致がなければ、前方で最も近い一致文の新での終点。
    一致が 1 件もなければ 0。
    """
    index = old_record["index"]
    following = [i for i in sorted(old_to_new) if i > index]
    if following:
        return old_to_new[following[0]][0]
    preceding = [i for i in sorted(old_to_new) if i < index]
    if preceding:
        return old_to_new[preceding[-1]][1]
    return 0


def _sentence_entry(record: Dict) -> Dict:
    return {
        "start": record["start"],
        "end": record["end"],
        "sentence_sha256": record["sha256"],
        "text": record["text"],
    }


@dataclass
class VersionDiffResult:
    """diff レーンの結果。payload は --json-file の形そのもの。"""
    payload: Dict
    review_out: Dict[str, Dict[str, str]]
    old_sentence_count: int
    new_sentence_count: int


def diff_documents(documents_old: Dict[str, str],
                   documents_new: Dict[str, str],
                   *,
                   lang: str = "auto",
                   directory_mode: bool = False,
                   quantifier_vocab: Optional[Tuple[str, ...]] = None,
                   modifier_vocab: Optional[Tuple[str, ...]] = None,
                   polarity_vocab: Optional[Tuple[str, ...]] = None,
                   review_entries: Optional[Dict] = None,
                   audit_entries: Optional[Dict] = None,
                   order: str = "position",
                   only_tags: Optional[Tuple[str, ...]] = None,
                   old_sha256=None,
                   new_sha256=None,
                   version: Optional[str] = None,
                   ) -> VersionDiffResult:
    """版の比較の本体(決定論的)。

    documents_old / documents_new は ファイル名 -> 本文 の辞書。単一ファイル
    のときも 1 件の辞書で渡す(directory_mode=False なら出力にファイル名は
    現れない)。lang は ja | en | auto(auto は監査レーンと同じ決定論的な
    かな文字比率で解決する)。語彙を指定しないときは既定語彙 v1 を使う。

    対応づけ・タグ・キューは固定の順路で決定論的に組み立てる。確認の状態
    (review_entries・audit_entries)は、新の文のハッシュが旧の版で checked
    だった文に checked を引き継ぎ、他は pending。--order density は付いた
    タグの数の多い順(同数は位置順)、--only は指定したタグを持つ変更だけを
    出す(changes と queue を絞り込み、seq は位置順で番号し直す)。
    """
    if lang not in ("ja", "en", "auto"):
        raise DiffInputError("unsupported lang: %r (valid: ja, en, auto)" % lang)
    if order not in ("position", "density"):
        raise DiffInputError(
            "unsupported order: %r (valid: position, density)" % order)
    if only_tags:
        unknown = [t for t in only_tags if t not in ALL_TAGS]
        if unknown:
            raise DiffInputError(
                "unknown tag for --only: %s (valid: %s)"
                % (", ".join(unknown), ", ".join(ALL_TAGS)))
    resolved_lang = lang
    if resolved_lang == "auto":
        from .cli import resolve_audit_lang

        resolved_lang = resolve_audit_lang(
            {**documents_old, **documents_new}, lang)

    if not directory_mode:
        # 単一ファイルどうしの比較。名前が違っても 1 対 1 で比べるため、
        # 内部では共通の 1 つのキーに整理する(ファイル名は出力に現れない)。
        old_items = sorted(documents_old.items())
        new_items = sorted(documents_new.items())
        documents_old = {"document": old_items[0][1]}
        documents_new = {"document": new_items[0][1]}

    quant_vocab = quantifier_vocab
    mod_vocab = modifier_vocab
    pol_vocab = polarity_vocab
    if quant_vocab is None:
        quant_vocab = DEFAULT_VOCAB_EN if resolved_lang == "en" else DEFAULT_VOCAB
    if mod_vocab is None:
        mod_vocab = (DEFAULT_MODIFIER_VOCAB_EN if resolved_lang == "en"
                     else DEFAULT_MODIFIER_VOCAB)
    if pol_vocab is None:
        pol_vocab = POLARITY_VOCAB_EN if resolved_lang == "en" else POLARITY_VOCAB_JA

    old_records_by_file: Dict[str, List[Dict]] = {}
    new_records_by_file: Dict[str, List[Dict]] = {}
    old_sentence_count = 0
    new_sentence_count = 0
    for name in sorted(documents_old):
        records = _sentence_records(documents_old[name], resolved_lang)
        old_records_by_file[name] = records
        old_sentence_count += len(records)
    for name in sorted(documents_new):
        records = _sentence_records(documents_new[name], resolved_lang)
        new_records_by_file[name] = records
        new_sentence_count += len(records)

    counts = {
        "replaced": 0, "added": 0, "removed": 0, "moved": 0, "unchanged": 0,
        "files_added": 0, "files_removed": 0,
        "tags": {tag: 0 for tag in ALL_TAGS},
    }
    counts["files_added"] = len(sorted(set(documents_new) - set(documents_old)))
    counts["files_removed"] = len(sorted(set(documents_old) - set(documents_new)))

    internal_changes: List[Dict] = []
    common_names = sorted(set(documents_old) & set(documents_new))
    for name in common_names:
        old_records = old_records_by_file[name]
        new_records = new_records_by_file[name]
        unchanged, moved, replaced, removed_rest, added_rest = _align(
            old_records, new_records)
        counts["unchanged"] += len(unchanged)
        counts["moved"] += len(moved)

        old_to_new = {old["index"]: (new["start"], new["end"])
                      for old, new in unchanged}
        file_sort = name if directory_mode else ""

        for old_record, new_record, align_tags, _align_details in replaced:
            if old_record["normalized"] == new_record["normalized"]:
                tags = [TAG_NORMALIZATION_ONLY]
                details: Dict[str, Dict] = {}
            else:
                tags, details = _replacement_tags(
                    old_record, new_record, new_records, resolved_lang,
                    quant_vocab, mod_vocab, pol_vocab)
            internal_changes.append({
                "_file": name,
                "_file_sort": file_sort,
                "_position": new_record["start"],
                "kind": KIND_REPLACED,
                "tags": tags,
                "old": _sentence_entry(old_record),
                "new": _sentence_entry(new_record),
                "details": details,
            })
        for old_record in removed_rest:
            internal_changes.append({
                "_file": name,
                "_file_sort": file_sort,
                "_position": _removed_anchor(old_record, old_records,
                                             old_to_new),
                "kind": KIND_REMOVED,
                "tags": [TAG_REMOVED_SENTENCE],
                "old": _sentence_entry(old_record),
                "new": None,
                "details": {},
            })
        for new_record in added_rest:
            internal_changes.append({
                "_file": name,
                "_file_sort": file_sort,
                "_position": new_record["start"],
                "kind": KIND_ADDED,
                "tags": [TAG_ADDED_SENTENCE],
                "old": None,
                "new": _sentence_entry(new_record),
                "details": {},
            })

    internal_changes.sort(key=_queue_sort_key)
    for seq, change in enumerate(internal_changes, 1):
        change["seq"] = seq
        counts[{"REPLACED": "replaced", "ADDED": "added",
                "REMOVED": "removed"}[change["kind"]]] += 1
        for tag in change["tags"]:
            counts["tags"][tag] += 1

    review_out = build_review_state(new_records_by_file, review_entries,
                                    audit_entries)

    selected = list(internal_changes)
    if only_tags:
        selected = [c for c in selected
                    if any(tag in only_tags for tag in c["tags"])]
        for seq, change in enumerate(selected, 1):
            change["seq"] = seq

    sort_key = _density_sort_key if order == "density" else _queue_sort_key
    queue = [change["seq"] for change in sorted(selected, key=sort_key)]

    changes: List[Dict] = []
    for change in selected:
        entry = {
            "seq": change["seq"],
            "kind": change["kind"],
            "tags": change["tags"],
            "old": change["old"],
            "new": change["new"],
            "details": change["details"],
            "status": _change_status(
                (change["new"] or change["old"])["sentence_sha256"],
                review_entries, audit_entries),
        }
        if directory_mode:
            entry["file"] = change["_file"]
        changes.append(entry)

    payload = {
        "changes": changes,
        "counts": counts,
        "lang": resolved_lang,
        "new_sha256": new_sha256,
        "old_sha256": old_sha256,
        "queue": queue,
    }
    if version is not None:
        payload["version"] = version
    return VersionDiffResult(payload=payload, review_out=review_out,
                             old_sentence_count=old_sentence_count,
                             new_sentence_count=new_sentence_count)


# ---------------------------------------------------------------------------
# 語彙ファイル(diff レーン用の薄い受け口)
# ---------------------------------------------------------------------------

def load_diff_vocab_file(path: str) -> Tuple[str, ...]:
    """語彙ファイル(1 行 1 パターン・# コメント)を読む(監査レーンと同じ)。"""
    try:
        return load_vocab_file(path)
    except FileNotFoundError as e:
        raise DiffInputError(str(e))
    except TagFileError as e:
        raise DiffInputError(str(e))


def load_diff_audit_tags(path: str) -> Dict[str, Dict[str, Optional[str]]]:
    """既存の確認の記録ファイル(backing/scope)を読む(形式は変えない)。"""
    try:
        return load_tags_file(path)
    except FileNotFoundError as e:
        raise DiffInputError(str(e))
    except TagFileError as e:
        raise DiffInputError(str(e))
