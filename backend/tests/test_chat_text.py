"""文本清洗、分句与意图判断的回归测试。"""
from app.services.chat.text import (
    FALLBACK_ANSWER,
    _bad_intro_sentence,
    _clean_answer_text,
    _ensure_sentence_end,
    _finalize_answer_text,
    _is_biography_query,
    _is_creator_query,
    _is_intro_query,
    _normalize_question_prefix,
    _split_sentences,
)


def test_split_sentences_keeps_terminators():
    assert _split_sentences("第一句。第二句！第三句？") == ["第一句。", "第二句！", "第三句？"]


def test_finalize_returns_fallback_for_blank_answer():
    assert _finalize_answer_text("  \n ") == FALLBACK_ANSWER


def test_finalize_removes_source_line_and_keeps_content():
    raw = "来源：某百科\n杨过是《神雕侠侣》的男主角。"
    assert _finalize_answer_text(raw) == "杨过是《神雕侠侣》的男主角。"


def test_finalize_rejects_incomplete_tail():
    assert _finalize_answer_text("人物如下：") == FALLBACK_ANSWER


def test_clean_answer_text_strips_markdown_and_references():
    raw = "## 杨过\n\n杨过是**主角**，见[1]。\n参考：某百科"
    assert _clean_answer_text(raw) == "杨过是主角，见。"


def test_intent_helpers():
    assert _is_intro_query("介绍一下杨过")
    assert _is_biography_query("郭靖生平")
    assert _is_creator_query("降龙十八掌是谁创的")
    assert _bad_intro_sentence("不详")
    assert _bad_intro_sentence("短句")
    assert not _bad_intro_sentence("杨过是《神雕侠侣》的男主角，幼年经历坎坷。")


def test_normalize_question_prefix_and_sentence_end():
    assert _normalize_question_prefix("请介绍一下张无忌") == "张无忌"
    assert _ensure_sentence_end("杨过") == "杨过。"
    assert _ensure_sentence_end("杨过！") == "杨过！"
