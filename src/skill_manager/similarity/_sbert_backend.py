"""SBERT 可选后端 — 语义嵌入增强.

提供惰性加载的 SentenceTransformer 封装，
支持 embedding 缓存（JSON 文件持久化）以加速增量更新。

仅在 `pip install skill-manager[sbert]` 后可用。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

from skill_manager.domain.canonical import CanonicalSkill
from skill_manager.similarity.models import CachedEmbedding
from skill_manager.similarity.text_processor import content_hash, extract_skill_text

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = "data/similarity"
DEFAULT_CACHE_FILE = "embeddings.json"


class SbertBackend:
    """可选的 SBERT 语义相似度后端.

    特性：
    - 惰性加载模型（首次 encode 时加载）
    - embedding 缓存持久化到 JSON
    - content_hash 校验增量更新
    - 线程安全
    """

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        cache_dir: str | Path | None = None,
    ) -> None:
        """初始化 SBERT 后端.

        Args:
            model_name: SentenceTransformer 模型名
            cache_dir: embedding 缓存目录（默认 data/similarity）

        Raises:
            ImportError: 如果 sentence-transformers 未安装
        """
        try:
            from sentence_transformers import SentenceTransformer  # noqa: F401
        except ImportError:
            raise ImportError(
                "SBERT 后端需要安装 sentence-transformers。\n"
                "运行: pip install skill-manager[sbert]"
            )

        self._model_name = os.environ.get("SKILL_SBERT_MODEL_PATH", model_name)
        self._model: Optional[object] = None  # SentenceTransformer

        if cache_dir is None:
            cache_dir = os.environ.get(
                "SKILL_SBERT_CACHE_DIR", DEFAULT_CACHE_DIR
            )
        self._cache_dir = Path(cache_dir)
        self._cache_path = self._cache_dir / DEFAULT_CACHE_FILE
        self._cache_dir.mkdir(parents=True, exist_ok=True)

        # 内存缓存: {skill_id → (embedding, content_hash)}
        self._embeddings: dict[str, tuple[list[float], str]] = {}
        self._lock = threading.Lock()

        # 加载持久化缓存
        self._load_cache()

    # ---- 公开 API ----

    def encode_skills(self, skills: list[CanonicalSkill]) -> None:
        """批量编码技能（惰性加载模型 + 缓存复用）.

        编码结果写入内存缓存 + 持久化 JSON。

        Args:
            skills: CanonicalSkill 列表
        """
        self._ensure_model()

        # 检查哪些技能需要重新编码
        to_encode: list[CanonicalSkill] = []
        for skill in skills:
            h = content_hash(skill)
            if skill.id in self._embeddings:
                _, cached_hash = self._embeddings[skill.id]
                if cached_hash == h:
                    continue  # 缓存命中
            to_encode.append(skill)

        if not to_encode:
            return

        # 批量 encode
        texts = [extract_skill_text(s) for s in to_encode]
        embeddings = self._model.encode(texts, show_progress_bar=False)

        with self._lock:
            for skill, emb in zip(to_encode, embeddings):
                h = content_hash(skill)
                emb_list = emb.tolist() if hasattr(emb, "tolist") else list(emb)
                self._embeddings[skill.id] = (emb_list, h)

            self._save_cache()

    def similarity(
        self, skill_a: CanonicalSkill, skill_b: CanonicalSkill
    ) -> float:
        """计算两个技能的 SBERT 余弦相似度.

        确保两个技能都已编码。

        Args:
            skill_a: 技能 A
            skill_b: 技能 B

        Returns:
            余弦相似度 [0, 1]
        """
        # 确保已编码
        for skill in (skill_a, skill_b):
            h = content_hash(skill)
            if skill.id not in self._embeddings:
                self.encode_skills([skill])
            else:
                _, cached_hash = self._embeddings[skill.id]
                if cached_hash != h:
                    self.encode_skills([skill])

        emb_a, _ = self._embeddings[skill_a.id]
        emb_b, _ = self._embeddings[skill_b.id]

        return _cosine_similarity(emb_a, emb_b)

    def invalidate_cache(self, skill_id: str) -> None:
        """清除指定技能的 embedding 缓存.

        Args:
            skill_id: 技能 ID
        """
        with self._lock:
            self._embeddings.pop(skill_id, None)
            self._save_cache()

    # ---- 内部方法 ----

    def _ensure_model(self) -> None:
        """惰性加载 SentenceTransformer 模型."""
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            from sentence_transformers import SentenceTransformer

            # 支持环境变量指向本地模型
            model_path = os.environ.get("SKILL_SBERT_MODEL_PATH", self._model_name)
            self._model = SentenceTransformer(model_path)
            logger.info("SBERT model loaded: %s", model_path)

    def _load_cache(self) -> None:
        """从 JSON 文件加载 embedding 缓存."""
        if not self._cache_path.exists():
            return

        try:
            with open(self._cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                "Failed to load embedding cache, rebuilding: %s", e
            )
            return

        count = 0
        for skill_id, entry in data.items():
            if isinstance(entry, dict):
                emb = entry.get("embedding")
                h = entry.get("content_hash", "")
                if emb and isinstance(emb, list):
                    self._embeddings[skill_id] = (emb, h)
                    count += 1

        logger.info(
            "Loaded %d embeddings from cache: %s", count, self._cache_path
        )

    def _save_cache(self) -> None:
        """持久化 embedding 到 JSON 文件（调用方持有锁）."""
        data: dict[str, CachedEmbedding] = {}
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        for skill_id, (emb, h) in self._embeddings.items():
            data[skill_id] = {
                "content_hash": h,
                "embedding": emb,
                "updated_at": now,
            }

        try:
            with open(self._cache_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError as e:
            logger.error("Failed to save embedding cache: %s", e)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """计算两个向量的余弦相似度.

    Args:
        a: 向量 A
        b: 向量 B

    Returns:
        余弦相似度 [0, 1]
    """
    import math

    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x ** 2 for x in a))
    norm_b = math.sqrt(sum(y ** 2 for y in b))

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return max(0.0, min(1.0, dot / (norm_a * norm_b)))
