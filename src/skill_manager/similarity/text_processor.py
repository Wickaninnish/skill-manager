"""文本处理器 — 从 CanonicalSkill 萃取结构化文本.

提供纯 Python 的文本分词、n-gram 和哈希功能，
零外部依赖。
"""

from __future__ import annotations

import hashlib
import re
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill

# 简单停用词集合（中英文通用高频词）
_STOP_WORDS: set[str] = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been",
    "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "and", "or", "but", "not", "this", "that", "it", "as",
    "的", "是", "在", "了", "和", "与", "或", "不", "这", "那",
    "可以", "使用", "一个", "进行", "通过", "需要",
}


def extract_skill_text(skill: CanonicalSkill) -> str:
    """从 CanonicalSkill 萃取加权拼接文本.

    权重设计：
    - name: 重复 3 次（最高权重）
    - description: 重复 2 次
    - triggers: 重复 2 次（作为"任务代理信号"）
    - instructions[:500]: 1 次

    Args:
        skill: CanonicalSkill 实例

    Returns:
        加权拼接后的文本
    """
    parts: list[str] = []

    # name × 3
    name = skill.name.strip()
    if name:
        parts.extend([name] * 3)

    # description × 2
    desc = skill.description.strip()
    if desc:
        parts.extend([desc] * 2)

    # triggers × 2
    triggers = [t.strip() for t in skill.triggers if t.strip()]
    if triggers:
        parts.extend([" ".join(triggers)] * 2)

    # instructions[:500] × 1
    instr = skill.instructions.strip()
    if instr:
        parts.append(instr[:500])

    return " ".join(parts)


def tokenize(text: str, n: int = 2) -> list[str]:
    """字符级 n-gram 分词.

    中英文通用，无需外部分词库。
    例如: "部署应用" (n=2) → ["部署", "署应", "应用"]

    Args:
        text: 输入文本
        n: n-gram 大小（默认 2）

    Returns:
        n-gram token 列表
    """
    if not text or n <= 0:
        return []

    # 统一小写
    text = text.lower()
    # 压缩空白
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) < n:
        return [text]

    return [text[i : i + n] for i in range(len(text) - n + 1)]


def extract_key_phrases(text: str, min_len: int = 2) -> set[str]:
    """提取关键短语（空格分词 + 停用词过滤）.

    Args:
        text: 输入文本
        min_len: 最小短语长度

    Returns:
        关键短语集合
    """
    if not text:
        return set()

    # 小写 + 分词
    words = re.findall(r"\w+", text.lower())
    # 停用词过滤 + 最短长度
    return {
        w for w in words
        if w not in _STOP_WORDS and len(w) >= min_len
    }


def content_hash(skill: CanonicalSkill) -> str:
    """计算技能的确定性内容哈希（sha256）.

    用于 embedding 缓存校验——内容不变则无需重新编码。

    Args:
        skill: CanonicalSkill 实例

    Returns:
        sha256 十六进制字符串
    """
    text = extract_skill_text(skill)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pair_content_hash(skill_a: CanonicalSkill, skill_b: CanonicalSkill) -> str:
    """计算技能对的确定性内容哈希 — 与顺序无关.

    对两个技能的 instructions 做字典序排序后拼接哈希，
    确保 pair_content_hash(a, b) == pair_content_hash(b, a)。

    Args:
        skill_a: 技能 A
        skill_b: 技能 B

    Returns:
        sha256 十六进制字符串
    """
    instr_a = skill_a.instructions.strip()
    instr_b = skill_b.instructions.strip()
    # 字典序排序确保顺序无关
    if instr_a < instr_b:
        combined = instr_a + "\x00" + instr_b
    else:
        combined = instr_b + "\x00" + instr_a
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def jaccard_similarity(set_a: set[str], set_b: set[str]) -> float:
    """计算两个集合的 Jaccard 相似度.

    Args:
        set_a: 集合 A
        set_b: 集合 B

    Returns:
        Jaccard 系数 [0, 1]
    """
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0

    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union
