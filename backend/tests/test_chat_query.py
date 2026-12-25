"""意图分类、检索参数与答案校验的回归测试。"""
from types import SimpleNamespace

from app.services.chat.query import (
    _allow_llm_generation,
    _classify_question_intent,
    _dynamic_score_threshold,
    _dynamic_top_k,
    _retrieval_confidence,
    _rewrite_query,
    _validate_final_answer,
)


def test_classify_common_intents():
    assert _classify_question_intent("按时间先后排序：郭靖学降龙十八掌、郭靖守襄阳、郭靖遇周伯通、第二次华山论剑") == "sort"
    assert _classify_question_intent("武当七侠分别是谁？") == "list"
    assert _classify_question_intent("杨过的师父是谁？") == "relation"
    assert _classify_question_intent("降龙十八掌是谁创的？") == "creator"
    assert _classify_question_intent("郭靖为什么要守襄阳") == "cause"


def test_dynamic_retrieval_parameters():
    question = "按时间先后排序：郭靖学降龙十八掌、郭靖守襄阳、郭靖遇周伯通、第二次华山论剑"
    assert _dynamic_top_k(question, "sort", 5) == 18
    assert _dynamic_score_threshold(question, "sort", 0.35) == 0.2


def test_empty_results_have_no_confidence():
    assert _retrieval_confidence("杨过", []) == {
        "level": "none",
        "best_score": 0.0,
        "exact_entity": False,
        "keyword_hits": 0,
    }


def test_llm_generation_depends_on_evidence_for_every_intent():
    for intent in ("list", "count", "sort", "yes_no", "fact", "intro", "relation"):
        for level in ("strong", "medium", "weak", "none"):
            assert _allow_llm_generation(intent, {"level": level}) == (level in {"strong", "medium"})


def test_validate_final_answer_reports_source_leak():
    issues = _validate_final_answer("问题", "答案中有 ## 标题", [], "fact", {"level": "strong"})
    assert "raw_chunk_or_source_leak" in issues


def test_validate_final_answer_blocks_weak_retrieval_answer():
    issues = _validate_final_answer("问题", "某个回答", [], "list", {"level": "weak"})
    assert "weak_retrieval_answer" in issues
    assert "list_answer_not_structured" in issues


def test_rewrite_query_uses_previous_question_topic():
    history = [SimpleNamespace(question="杨过是谁", answer="杨过是《神雕侠侣》的男主角。")]
    rewritten = _rewrite_query("他的师父是谁", history)
    assert "杨过" in rewritten
    assert rewritten == "杨过的师父是谁"
    assert _rewrite_query("杨过的师父是谁", history) == "杨过的师父是谁"
