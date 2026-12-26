"""The version-diff lane: alignment, observation tags, queue and the
review state.

Every expectation of the diff lane runs as an automated test: the
pairing path (longest common subsequence over the sentence hashes,
moved sentences, normalization-only pairs, the strict-rational Dice
greedy pairing at its 1/2 floor, removals and additions), the closed
tag vocabulary (numbers, dates, polarity parity, quantifiers,
citations, parentheticals, headings), the queue ordering, the review
inheritance over --review / --audit-tags shapes, and the CLI surface
(exit codes, --json-file / --review-out determinism, the existing-output
guard, directory inputs).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sieve_referee.diff_engine import (  # noqa: E402
    ALL_TAGS,
    DICE_THRESHOLD,
    KIND_ADDED,
    KIND_REMOVED,
    KIND_REPLACED,
    TAG_ADDED_SENTENCE,
    TAG_CITATION_CHANGED,
    TAG_DATE_CHANGED,
    TAG_HEADING_CHANGED,
    TAG_NUMBER_CHANGED,
    TAG_NORMALIZATION_ONLY,
    TAG_PARENTHETICAL_CHANGED,
    TAG_POLARITY_FLIPPED,
    TAG_QUANTIFIER_CHANGED,
    TAG_REMOVED_SENTENCE,
    _bigrams,
    _dice,
    _replacement_tags,
    _sentence_records,
    diff_documents,
)
from sieve_referee.diff_engine import normalize_sentence  # noqa: E402

OLD = ("本剤は成人の30%に効果があった（n=120、2025年調査）。"
       "副作用はない。ただし高齢者は対象外である。")
NEW = ("本剤は成人の50%に効果があった。副作用は必ずない。"
       "高齢者にも使える。2026年に追加調査を行った。")


def sha_of(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def diff(old_text, new_text, **kwargs):
    return diff_documents({"document": old_text}, {"document": new_text},
                          version="1.7.0", **kwargs)


def tags_of_kinds(payload, kind):
    return [c["tags"] for c in payload["changes"] if c["kind"] == kind]


class TestAlignmentPath(unittest.TestCase):

    def test_dice_floor_is_exact_one_half(self):
        self.assertEqual(DICE_THRESHOLD, 1 / 2)

    def test_dice_coefficients_are_exact_rationals(self):
        old_s, new_s = "本剤は成人の30%に効果があった（n=120、2025年調査）。", \
            "本剤は成人の50%に効果があった。"
        got = _dice(_bigrams(normalize_sentence(old_s)),
                    _bigrams(normalize_sentence(new_s)))
        self.assertEqual(str(got), "26/47")
        got = _dice(_bigrams(normalize_sentence("副作用はない。")),
                    _bigrams(normalize_sentence("副作用は必ずない。")))
        self.assertEqual(str(got), "5/7")
        got = _dice(_bigrams(normalize_sentence("ただし高齢者は対象外である。")),
                    _bigrams(normalize_sentence("高齢者にも使える。")))
        self.assertEqual(str(got), "2/7")

    def test_sentence_counts_of_the_reference_pair(self):
        self.assertEqual(len(_sentence_records(OLD, "ja")), 3)
        self.assertEqual(len(_sentence_records(NEW, "ja")), 4)

    def test_reference_pair_alignment(self):
        result = diff(OLD, NEW, lang="ja")
        counts = result.payload["counts"]
        self.assertEqual(
            (counts["replaced"], counts["added"], counts["removed"],
             counts["moved"], counts["unchanged"]), (2, 2, 1, 0, 0))
        self.assertEqual(
            [c["old"]["text"] for c in result.payload["changes"]
             if c["kind"] == KIND_REMOVED],
            ["ただし高齢者は対象外である。"])
        self.assertEqual(
            [c["new"]["text"] for c in result.payload["changes"]
             if c["kind"] == KIND_ADDED],
            ["高齢者にも使える。", "2026年に追加調査を行った。"])

    def test_moved_sentences_ride_the_count_only(self):
        old_doc = "一つ目の文。二つ目の文。三つ目の文。"
        new_doc = "三つ目の文。一つ目の文。二つ目の文。"
        result = diff(old_doc, new_doc, lang="ja")
        # 最長共通部分列で一致した文は変更なし。残った 1 文だけ MOVED。
        self.assertEqual(result.payload["counts"]["moved"], 1)
        self.assertEqual(result.payload["counts"]["unchanged"], 2)
        self.assertEqual(result.payload["changes"], [])
        self.assertEqual(result.payload["queue"], [])

    def test_duplicate_sentence_leftovers_pair_as_moved(self):
        old_doc = "同じ文。違う文。同じ文。締めの文。"
        new_doc = "違う文。同じ文。同じ文。新しい文。締めの文。"
        result = diff(old_doc, new_doc, lang="ja")
        counts = result.payload["counts"]
        self.assertEqual(counts["moved"] + counts["unchanged"], 4)
        self.assertEqual(
            (counts["added"], counts["removed"], counts["replaced"],
             counts["moved"]), (1, 0, 0, 1))

    def test_identical_input_has_no_changes_and_empty_queue(self):
        one = diff(OLD, OLD, lang="ja")
        two = diff(OLD, OLD, lang="ja")
        self.assertEqual(one.payload["changes"], [])
        self.assertEqual(one.payload["queue"], [])
        self.assertEqual(one.payload["counts"]["unchanged"], 3)
        self.assertEqual(
            json.dumps(one.payload, ensure_ascii=False, sort_keys=True),
            json.dumps(two.payload, ensure_ascii=False, sort_keys=True))


class TestNormalizationOnly(unittest.TestCase):

    def test_fullwidth_digits_map_to_normalization_only(self):
        result = diff("売上は１２０万円です。", "売上は120万円です。", lang="ja")
        self.assertEqual(tags_of_kinds(result.payload, KIND_REPLACED),
                         [[TAG_NORMALIZATION_ONLY]])

    def test_fullwidth_space_maps_to_normalization_only(self):
        result = diff("売上は　120万円です。", "売上は 120万円です。", lang="ja")
        self.assertEqual(tags_of_kinds(result.payload, KIND_REPLACED),
                         [[TAG_NORMALIZATION_ONLY]])

    def test_fullwidth_space_is_listed_under_only_filter(self):
        result = diff("売上は　120万円です。\nその他の文。",
                      "売上は 120万円です。\nその他の文。", lang="ja",
                      only_tags=(TAG_NORMALIZATION_ONLY,))
        self.assertEqual(len(result.payload["queue"]), 1)

    def test_value_change_carries_number_changed_only(self):
        result = diff("売上は１２０万円です。", "売上は150万円です。", lang="ja")
        self.assertEqual(tags_of_kinds(result.payload, KIND_REPLACED),
                         [[TAG_NUMBER_CHANGED]])
        details = result.payload["changes"][0]["details"][TAG_NUMBER_CHANGED]
        self.assertEqual(details, {"removed": ["120万円"],
                                   "added": ["150万円"]})

    def test_normalization_only_pairs_carry_no_other_tag(self):
        result = diff("本剤は成人の３０％に効果があった。",
                      "本剤は成人の30%に効果があった。", lang="ja")
        self.assertEqual(result.payload["changes"][0]["tags"],
                         [TAG_NORMALIZATION_ONLY])


class TestObservationTags(unittest.TestCase):

    def test_reference_pair_tags_in_canonical_order(self):
        result = diff(OLD, NEW, lang="ja")
        effect = result.payload["changes"][0]
        self.assertEqual(effect["tags"],
                         [TAG_NUMBER_CHANGED, TAG_DATE_CHANGED,
                          TAG_PARENTHETICAL_CHANGED])
        self.assertEqual(effect["details"][TAG_NUMBER_CHANGED],
                         {"removed": ["30%", "120", "2025"],
                          "added": ["50%"]})
        self.assertEqual(effect["details"][TAG_DATE_CHANGED],
                         {"removed": ["2025年"], "added": []})
        self.assertEqual(effect["details"][TAG_PARENTHETICAL_CHANGED],
                         {"removed": ["(n=120、2025年調査)"], "added": []})

    def test_side_effect_pair_carries_quantifier_only(self):
        result = diff(OLD, NEW, lang="ja")
        side_effect = [c for c in result.payload["changes"]
                       if c["kind"] == KIND_REPLACED
                       and c["old"]["text"] == "副作用はない。"][0]
        self.assertEqual(side_effect["tags"], [TAG_QUANTIFIER_CHANGED])
        self.assertEqual(side_effect["details"][TAG_QUANTIFIER_CHANGED],
                         {"removed": [], "added": ["必ず"]})

    def test_removed_and_added_sentences_carry_their_tags(self):
        result = diff(OLD, NEW, lang="ja")
        self.assertEqual(tags_of_kinds(result.payload, KIND_REMOVED),
                         [[TAG_REMOVED_SENTENCE]])
        self.assertEqual(tags_of_kinds(result.payload, KIND_ADDED),
                         [[TAG_ADDED_SENTENCE]] * 2)

    def _tag_rule(self, old_s, new_s, lang="ja"):
        old_rec = _sentence_records(old_s, lang)[0]
        new_rec = _sentence_records(new_s, lang)[0]
        vocab = ("すべて",) if lang == "ja" else ("must",)
        modifiers = ("必ず",) if lang == "ja" else ("certainly",)
        polarity = ("ない", "ません", "なかった", "ず", "ぬ", "できな", "ではな") \
            if lang == "ja" else ("cannot", "never", "not", "n't", "no")
        tags, _details = _replacement_tags(old_rec, new_rec, [new_rec],
                                           lang, vocab, modifiers, polarity)
        return tags

    def test_polarity_rule_on_a_replaced_pair(self):
        # 裸の最小対は Dice の下限を満たさないため対応づけの対象にならない。
        # タグの規則は、REPLACED になった対に対して機械で確かめられる。
        self.assertIn(TAG_POLARITY_FLIPPED,
                      self._tag_rule("できる。", "できない。"))
        self.assertIn(TAG_POLARITY_FLIPPED,
                      self._tag_rule("効果がない。", "効果がある。"))
        self.assertIn(TAG_POLARITY_FLIPPED,
                      self._tag_rule("This works.", "This does not work.",
                                     "en"))
        self.assertIn(TAG_POLARITY_FLIPPED,
                      self._tag_rule("It cannot run.", "It can run.", "en"))
        # 両方に否定が 1 つずつある対には付かない。
        self.assertNotIn(TAG_POLARITY_FLIPPED,
                         self._tag_rule("副作用はない。", "副作用は必ずない。"))
        self.assertNotIn(TAG_POLARITY_FLIPPED,
                         self._tag_rule("This does not work.",
                                        "It does not work either.", "en"))

    def test_polarity_rule_end_to_end_with_context(self):
        result = diff("この方法は誰にでも使える。", "この方法は誰にでも使えない。",
                      lang="ja")
        self.assertIn(TAG_POLARITY_FLIPPED,
                      result.payload["changes"][0]["tags"])
        result = diff("この薬には効果がない。", "この薬には効果がある。", lang="ja")
        self.assertIn(TAG_POLARITY_FLIPPED,
                      result.payload["changes"][0]["tags"])
        result = diff("確認せず終わる。", "確認して終わる。", lang="ja")
        self.assertIn(TAG_POLARITY_FLIPPED,
                      result.payload["changes"][0]["tags"])

    def test_citation_changed_covers_urls_refs_and_marks(self):
        result = diff("出典は https://example.com/a を参照。",
                      "出典は https://example.com/b を参照。", lang="ja")
        self.assertEqual(result.payload["changes"][0]["tags"],
                         [TAG_CITATION_CHANGED])
        self.assertEqual(
            result.payload["changes"][0]["details"][TAG_CITATION_CHANGED],
            {"removed": ["https://example.com/a"],
             "added": ["https://example.com/b"]})
        result = diff("結果は良い（n=120）。", "結果は良い（n=240）。", lang="ja")
        self.assertIn(TAG_PARENTHETICAL_CHANGED,
                      result.payload["changes"][0]["tags"])

    def test_heading_change_counts_sentences_under_it(self):
        result = diff("# はじめに\nこれは旧の本文です。\n本文が続きます。\n",
                      "# はじめにおいて\nこれは旧の本文です。\n本文が続きます。\n",
                      lang="ja")
        self.assertEqual(result.payload["changes"][0]["tags"],
                         [TAG_HEADING_CHANGED])
        self.assertEqual(
            result.payload["changes"][0]["details"][TAG_HEADING_CHANGED],
            {"new_sentences_under": 2})

    def test_heading_change_sorts_before_its_section(self):
        result = diff("# 見出し\n数値は30%です。\n",
                      "# 見出し後\n数値は50%です。\n", lang="ja")
        self.assertEqual(result.payload["queue"], [1, 2])
        self.assertEqual(result.payload["changes"][0]["tags"],
                         [TAG_HEADING_CHANGED])

    def test_tag_less_replaced_stays_in_the_output(self):
        result = diff("本日は晴天なり。", "本日は快晴なり。", lang="ja")
        self.assertEqual(result.payload["changes"][0]["kind"], KIND_REPLACED)
        self.assertEqual(result.payload["changes"][0]["tags"], [])
        self.assertEqual(len(result.payload["queue"]), 1)

    def test_tag_vocabulary_is_closed_and_ordered(self):
        self.assertEqual(
            ALL_TAGS,
            ("NUMBER_CHANGED", "DATE_CHANGED", "POLARITY_FLIPPED",
             "QUANTIFIER_CHANGED", "CITATION_CHANGED",
             "PARENTHETICAL_CHANGED", "HEADING_CHANGED",
             "NORMALIZATION_ONLY", "ADDED_SENTENCE", "REMOVED_SENTENCE"))

    def test_auto_language_resolves_like_the_audit_lane(self):
        result = diff(OLD, NEW, lang="auto")
        self.assertEqual(result.payload["lang"], "ja")
        result = diff("All nodes must sync.", "Some nodes must sync.",
                      lang="auto")
        self.assertEqual(result.payload["lang"], "en")
        self.assertEqual(result.payload["changes"][0]["tags"],
                         [TAG_QUANTIFIER_CHANGED])

    def test_positions_reach_the_raw_file_text(self):
        old_text = "　最初の文。次の文。"
        result = diff(old_text, "最初の文。変わった文。", lang="ja")
        removed = [c for c in result.payload["changes"]
                   if c["kind"] == KIND_REMOVED][0]
        self.assertEqual(
            old_text[removed["old"]["start"]:removed["old"]["end"]],
            "次の文。")
        added = [c for c in result.payload["changes"]
                 if c["kind"] == KIND_ADDED][0]
        self.assertEqual(added["new"]["text"], "変わった文。")


class TestQueueAndReview(unittest.TestCase):

    def test_only_filter_shows_tagged_changes_only(self):
        result = diff(OLD, NEW, lang="ja", only_tags=(TAG_NUMBER_CHANGED,))
        self.assertEqual(len(result.payload["queue"]), 1)
        self.assertIn(TAG_NUMBER_CHANGED,
                      result.payload["changes"][0]["tags"])

    def test_density_order_puts_the_most_tagged_change_first(self):
        result = diff(OLD, NEW, lang="ja", order="density")
        first = result.payload["changes"][0]
        self.assertEqual(first["kind"], KIND_REPLACED)
        self.assertEqual(len(first["tags"]), 3)
        self.assertIn(TAG_NUMBER_CHANGED, first["tags"])

    def test_review_status_inherits_through_the_new_side_hash(self):
        review = {sha_of("副作用は必ずない。"):
                  {"status": "checked", "note": "利用者の確認"}}
        result = diff(OLD, NEW, lang="ja", review_entries=review)
        statuses = {(c["kind"], (c["new"] or c["old"])["text"]): c["status"]
                    for c in result.payload["changes"]}
        self.assertEqual(statuses[(KIND_REPLACED, "副作用は必ずない。")],
                         "checked")
        self.assertEqual(statuses[(KIND_ADDED, "高齢者にも使える。")],
                         "pending")

    def test_removed_change_inherits_through_the_old_side_hash(self):
        review = {sha_of("ただし高齢者は対象外である。"): {"status": "checked"}}
        result = diff(OLD, NEW, lang="ja", review_entries=review)
        removed = [c for c in result.payload["changes"]
                   if c["kind"] == KIND_REMOVED]
        self.assertEqual([c["status"] for c in removed], ["checked"])

    def test_review_out_carries_the_new_version_state(self):
        old2 = OLD + "既存の確認済みの文。"
        new2 = NEW + "既存の確認済みの文。"
        kept = sha_of("既存の確認済みの文。")
        result = diff(old2, new2, lang="ja",
                      review_entries={kept: {"status": "checked"}})
        self.assertEqual(len(result.review_out), 5)
        self.assertEqual(result.review_out[kept]["status"], "checked")
        self.assertEqual(result.review_out[sha_of("高齢者にも使える。")]
                         ["status"], "pending")

    def test_audit_records_inherit_as_checked(self):
        kept = sha_of("既存の確認済みの文。")
        audit = {kept: {"backing": "theorem", "scope": None,
                        "evidence": None}}
        result = diff(OLD + "既存の確認済みの文。",
                      NEW + "既存の確認済みの文。",
                      lang="ja", audit_entries=audit)
        self.assertEqual(result.review_out[kept]["status"], "checked")

    def test_notes_are_only_carried_over(self):
        review = {sha_of("副作用は必ずない。"):
                  {"status": "checked", "note": "利用者の記入"}}
        result = diff(OLD, NEW, lang="ja", review_entries=review)
        self.assertEqual(
            result.review_out[sha_of("副作用は必ずない。")].get("note"),
            "利用者の記入")
        self.assertTrue(
            all("note" not in v or isinstance(v["note"], str)
                for v in result.review_out.values()))


class TestDiffCli(unittest.TestCase):

    def _run(self, args, cwd=None):
        return subprocess.run(
            [sys.executable, "-m", "sieve_referee.diff_cli"] + args,
            capture_output=True, cwd=str(cwd or REPO_ROOT))

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.td = Path(self._tmp.name)
        self.old_f = self.td / "old.txt"
        self.new_f = self.td / "new.txt"
        self.old_f.write_text(OLD, encoding="utf-8")
        self.new_f.write_text(NEW, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_cli_reports_and_exit_zero_with_changes(self):
        proc = self._run([str(self.old_f), str(self.new_f), "--lang", "ja"])
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.decode("utf-8")
        self.assertIn("[1] REPLACED", out)
        self.assertIn("タグがないことは、変化がないことではありません", out)

    def test_cli_is_deterministic_byte_for_byte(self):
        one = self._run([str(self.old_f), str(self.new_f), "--lang", "ja"])
        two = self._run([str(self.old_f), str(self.new_f), "--lang", "ja"])
        self.assertEqual(
            (one.returncode, one.stdout, one.stderr),
            (two.returncode, two.stdout, two.stderr))

    def test_json_file_and_review_out_are_deterministic_sorted(self):
        json_path = self.td / "out" / "result.json"
        review_path = self.td / "state.json"
        proc = self._run([str(self.old_f), str(self.new_f), "--lang", "ja",
                          "--json-file", str(json_path),
                          "--review-out", str(review_path)])
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(list(payload.keys()), sorted(payload.keys()))
        self.assertEqual(payload["version"], "1.8.0")
        self.assertEqual(payload["old_sha256"],
                         "900243d007ad180e68a48c9ef2ebdbc69345c78543b8e9b4aaa6d7bfe6b0bfd1")
        state = json.loads(review_path.read_text(encoding="utf-8"))
        self.assertEqual(len(state), 4)
        self.assertEqual(set(v["status"] for v in state.values()),
                         {"pending"})

    def test_existing_output_target_stops_with_exit_two(self):
        json_path = self.td / "result.json"
        json_path.write_text("{}", encoding="utf-8")
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--json-file", str(json_path)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("already exists", proc.stderr.decode("utf-8"))
        review_path = self.td / "state.json"
        review_path.write_text("{}", encoding="utf-8")
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--review-out", str(review_path)])
        self.assertEqual(proc.returncode, 2)

    def test_directory_inputs_pair_same_named_files(self):
        old_dir = self.td / "old_dir"
        new_dir = self.td / "new_dir"
        old_dir.mkdir()
        new_dir.mkdir()
        (old_dir / "report.txt").write_text("最初の文。次の文。", encoding="utf-8")
        (old_dir / "notes.md").write_text("# 見出し\n本文です。", encoding="utf-8")
        (old_dir / "gone.txt").write_text("消えるファイルです。", encoding="utf-8")
        (new_dir / "report.txt").write_text("最初の文。変わった文。", encoding="utf-8")
        (new_dir / "notes.md").write_text("# 見出し変更\n本文です。", encoding="utf-8")
        (new_dir / "fresh.txt").write_text("新しいファイルです。", encoding="utf-8")
        proc = self._run([str(old_dir), str(new_dir), "--lang", "ja"])
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.decode("utf-8")
        self.assertIn("files: added 1, removed 1", out)
        self.assertIn("notes.md REPLACED", out)
        json_path = self.td / "dir.json"
        self._run([str(old_dir), str(new_dir), "--lang", "ja",
                   "--json-file", str(json_path)])
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(payload["old_sha256"]),
                         ["gone.txt", "notes.md", "report.txt"])
        self.assertEqual(sorted(payload["new_sha256"]),
                         ["fresh.txt", "notes.md", "report.txt"])
        self.assertEqual(payload["counts"]["files_added"], 1)
        self.assertEqual(payload["counts"]["files_removed"], 1)
        self.assertTrue(all("file" in c for c in payload["changes"]))

    def test_input_errors_exit_two(self):
        missing = self.td / "missing.txt"
        proc = self._run([str(missing), str(self.new_f)])
        self.assertEqual(proc.returncode, 2)
        sjis = self.td / "sjis.txt"
        sjis.write_bytes("機種依存の文字です。".encode("cp932"))
        proc = self._run([str(sjis), str(self.new_f)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not valid UTF-8", proc.stderr.decode("utf-8"))
        proc = self._run([str(self.old_f), str(self.td)])
        self.assertEqual(proc.returncode, 2)
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--only", "NOT_A_TAG"])
        self.assertEqual(proc.returncode, 2)

    def test_review_files_are_validated(self):
        bad = self.td / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--review", str(bad)])
        self.assertEqual(proc.returncode, 2)
        bad_status = self.td / "badstatus.json"
        bad_status.write_text(json.dumps({"a" * 64: {"status": "maybe"}}),
                              encoding="utf-8")
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--review", str(bad_status)])
        self.assertEqual(proc.returncode, 2)
        missing = self.td / "novocab.txt"
        proc = self._run([str(self.old_f), str(self.new_f),
                          "--audit-vocab", str(missing)])
        self.assertEqual(proc.returncode, 2)

    def test_review_round_trip_keeps_the_checked_state(self):
        old_f = self.td / "a.txt"
        new_f = self.td / "b.txt"
        old_f.write_text("変わらない文。数値は30%です。", encoding="utf-8")
        new_f.write_text("変わらない文。数値は50%です。", encoding="utf-8")
        state1 = self.td / "s1.json"
        proc = self._run([str(old_f), str(new_f), "--lang", "ja",
                          "--review-out", str(state1)])
        self.assertEqual(proc.returncode, 0)
        state = json.loads(state1.read_text(encoding="utf-8"))
        kept = sha_of("変わらない文。")
        state[kept]["status"] = "checked"
        state[kept]["note"] = "利用者の確認"
        review_in = self.td / "in.json"
        review_in.write_text(json.dumps(state, ensure_ascii=False),
                             encoding="utf-8")
        state2 = self.td / "s2.json"
        proc = self._run([str(old_f), str(new_f), "--lang", "ja",
                          "--review", str(review_in),
                          "--review-out", str(state2)])
        self.assertEqual(proc.returncode, 0)
        carried = json.loads(state2.read_text(encoding="utf-8"))
        self.assertEqual(carried[kept]["status"], "checked")
        self.assertEqual(carried[kept].get("note"), "利用者の確認")
        self.assertEqual(
            carried[sha_of("数値は50%です。")]["status"], "pending")

    def test_same_file_on_both_sides_is_a_clean_zero(self):
        proc = self._run([str(self.old_f), str(self.old_f), "--lang", "ja"])
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.decode("utf-8")
        self.assertIn("queue: 0 item(s)", out)
        self.assertIn("unchanged 3", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
