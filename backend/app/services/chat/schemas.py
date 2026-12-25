"""对话接口的请求模型。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict
from app.core.exceptions import BizError


class SessionIn(BaseModel):
    title: str = ""
    kb_ids: list[int] | None = None  # None=所有有权限的知识库
    top_k: int | None = None  # 会话级默认检索数量，None=使用全局默认/动态规则
    score_threshold: float | None = None  # 会话级默认相似度阈值


class SessionUpdate(BaseModel):
    """更新会话级检索设置；显式传 null 可清除并回退到全局配置。"""

    top_k: int | None = None
    score_threshold: float | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    question: str
    top_k: int | None = None
    score_threshold: float | None = None
    kb_ids: list[int] | None = None  # 覆盖会话的知识库选择；None=用会话默认
    document_format: str | None = None
    uploaded_start: str | None = None
    uploaded_end: str | None = None


def validate_retrieval(top_k: int | None, score_threshold: float | None) -> None:
    if top_k is not None and not 1 <= top_k <= 100:
        raise BizError(msg="top_k 必须在 1 到 100 之间", code=400)
    if score_threshold is not None and not 0 <= score_threshold <= 1:
        raise BizError(msg="相似度阈值必须在 0 到 1 之间", code=400)
