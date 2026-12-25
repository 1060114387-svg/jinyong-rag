"""离线或模型失败时，回答只能取自当前用户本次命中的材料。"""

import re

from app.rag.answer_extractor import extract_answer, plain_text
from app.services.chat.catalog_answer import lookup
from app.services.chat.evidence import cite, matching_sections, requires_passage
from app.services.chat.query import _fallback_for_query


def _from_documents(question, results, trace):
    sections = matching_sections(question, results)
    if sections:
        texts = {row["text"].partition("\n")[2].strip(): row for row in sections}
        if len(texts) > 1:
            return "", "conflict"
        text, row = next(iter(texts.items()))
        if plain_text(text):
            cite(trace, row)
            return text, "exact_document"
    if requires_passage(question) or re.search(
        r"第几[章回]|哪一[章回]|版本|新修版|旧版|原文|(?:不|别|不要)剧透", question
    ):
        return "", "specific_request"
    answer = lookup(question, results, trace)
    if answer:
        return answer, "catalog"
    match = extract_answer(question, results)
    if match:
        answer, row = match
        cite(trace, row)
        return answer, "retrieval_extractor"
    return "", "missing_evidence"


def local_answer(question, results, trace):
    answer, path = _from_documents(question, results, trace)
    if plain_text(answer) and trace.get("evidence"):
        trace["answer_path"] = path
        return answer
    trace.pop("evidence", None)
    trace["answer_path"] = "blocked:" + path
    return _fallback_for_query(question)
