"""LLM 终裁层 — 灰色地带技能对相似度仲裁.

可选后端，摹仿 _sbert_backend.py 的惰性加载 + 持久化缓存模式。
使用 httpx 直连 LLM API（非 openai SDK），零新增硬依赖。

仅在 `pip install httpx` + 配置 API key 后可用。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = "data/similarity"
DEFAULT_CACHE_FILE = "llm_adjudication_cache.json"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT = 10
DEFAULT_MAX_RETRIES = 2
DEFAULT_BATCH_SIZE = 10


class LlmAdjudicator:
    """可选的 LLM 终裁层 — 灰色地带技能对相似度仲裁.

    特性：
    - 惰性加载 httpx 客户端（首次调用时）
    - 持久化 JSON 缓存（基于 pair_content_hash）
    - 批量判断（≤10 对/次 LLM 调用）
    - 超时重试（10s × 2 次）
    - 双重检查锁线程安全
    - 任何失败静默回退（返回 uncertainty）
    """

    def __init__(
        self,
        model_name: str | None = None,
        cache_dir: str | Path | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
        batch_size: int | None = None,
    ) -> None:
        """初始化 LLM 终裁层.

        Args:
            model_name: LLM 模型名（默认从环境变量或 gpt-4o-mini）
            cache_dir: 缓存目录（默认 data/similarity）
            timeout: 超时秒数（默认 10）
            max_retries: 最大重试次数（默认 2）
            batch_size: 每批最多技能对数（默认 10）
        """
        self._available: bool = False
        self._client: Optional[object] = None  # httpx.Client
        self._model = model_name or os.environ.get(
            "SKILL_LLM_MODEL", DEFAULT_MODEL
        )
        self._timeout = timeout or int(
            os.environ.get("SKILL_LLM_TIMEOUT", str(DEFAULT_TIMEOUT))
        )
        self._max_retries = max_retries or int(
            os.environ.get("SKILL_LLM_MAX_RETRIES", str(DEFAULT_MAX_RETRIES))
        )
        self._batch_size = batch_size or int(
            os.environ.get("SKILL_LLM_BATCH_SIZE", str(DEFAULT_BATCH_SIZE))
        )
        self._api_key = os.environ.get("SKILL_LLM_API_KEY") or os.environ.get(
            "OPENAI_API_KEY", ""
        )
        self._api_url = os.environ.get("SKILL_LLM_API_URL") or os.environ.get(
            "OPENAI_BASE_URL", "https://api.openai.com/v1"
        )
        self._lock = threading.Lock()

        # 缓存
        if cache_dir is None:
            cache_dir = os.environ.get("SKILL_LLM_CACHE_DIR", DEFAULT_CACHE_DIR)
        self._cache_dir = Path(cache_dir)
        self._cache_path = self._cache_dir / DEFAULT_CACHE_FILE
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, dict[str, object]] = {}
        self._load_cache()

        # 检查 httpx 可用性
        try:
            import httpx  # noqa: F401
            self._available = True
        except ImportError:
            logger.info(
                "LLM arbiter not available (httpx not installed). "
                "Install with: pip install httpx"
            )

    # ---- 公开 API ----

    @property
    def available(self) -> bool:
        """LLM 终裁层是否可用."""
        return self._available and bool(self._api_key)

    def adjudicate_batch(
        self,
        skill_pairs: list[tuple[object, object]],
    ) -> list[dict[str, object]]:
        """批量判断技能对的相似关系.

        Args:
            skill_pairs: [(CanonicalSkill, CanonicalSkill), ...] 最多 batch_size 对

        Returns:
            [{"verdict": "duplicate|related|distinct|uncertain",
              "confidence": 0.0-1.0, "reason": "..."}, ...]
        """
        if not self.available:
            return [
                {"verdict": "uncertain", "confidence": 0.0, "reason": "LLM 不可用"}
            ] * len(skill_pairs)

        from skill_manager.similarity.text_processor import pair_content_hash

        # 查缓存
        results: list[dict[str, object] | None] = [None] * len(skill_pairs)
        uncached: list[int] = []
        uncached_pairs: list[tuple[object, object]] = []

        for i, (a, b) in enumerate(skill_pairs):
            h = pair_content_hash(a, b)
            with self._lock:
                if h in self._cache:
                    entry = self._cache[h]
                    if (
                        entry.get("skill_a_id") == getattr(a, "id", "")
                        and entry.get("skill_b_id") == getattr(b, "id", "")
                    ):
                        results[i] = {
                            "verdict": entry.get("verdict", "uncertain"),
                            "confidence": entry.get("confidence", 0.0),
                            "reason": entry.get("reason", "cached"),
                        }
                        continue
            uncached.append(i)
            uncached_pairs.append((a, b))

        if not uncached_pairs:
            return [r for r in results if r is not None]  # type: ignore[return-value]

        # 分批调用 LLM
        for batch_start in range(0, len(uncached_pairs), self._batch_size):
            batch_end = min(batch_start + self._batch_size, len(uncached_pairs))
            batch_pairs = uncached_pairs[batch_start:batch_end]
            batch_indices = uncached[batch_start:batch_end]

            llm_results = self._call_llm(batch_pairs)

            for j, (idx, result) in enumerate(zip(batch_indices, llm_results)):
                results[idx] = result
                # 写缓存
                a, b = batch_pairs[j]
                h = pair_content_hash(a, b)
                with self._lock:
                    self._cache[h] = {
                        "content_hash": h,
                        "verdict": result.get("verdict", "uncertain"),
                        "confidence": result.get("confidence", 0.0),
                        "reason": result.get("reason", ""),
                        "skill_a_id": getattr(a, "id", ""),
                        "skill_b_id": getattr(b, "id", ""),
                        "adjudicated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    }

        self._save_cache()
        return [r for r in results if r is not None]  # type: ignore[return-value]

    def invalidate_cache(self) -> None:
        """清除全部缓存."""
        with self._lock:
            self._cache.clear()
            self._save_cache()
            logger.info("LLM adjudication cache cleared")

    # ---- 内部方法 ----

    def _ensure_client(self) -> None:
        """惰性加载 httpx 客户端（双重检查锁）."""
        if self._client is not None:
            return
        with self._lock:
            if self._client is not None:
                return
            import httpx

            self._client = httpx.Client(
                timeout=httpx.Timeout(self._timeout),
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
            logger.info("LLM arbiter client initialized: %s", self._model)

    def _call_llm(
        self, skill_pairs: list[tuple[object, object]]
    ) -> list[dict[str, object]]:
        """调用 LLM 批量判断技能对关系（含重试）."""
        self._ensure_client()
        prompt = self._build_prompt(skill_pairs)
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": "你是一个技能相似度判定专家。只返回 JSON，无其他内容。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 500,
        }

        last_error = None
        for attempt in range(self._max_retries + 1):
            try:
                assert self._client is not None
                resp = self._client.post(
                    f"{self._api_url.rstrip('/')}/chat/completions",
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return self._parse_response(content, len(skill_pairs))
            except Exception as e:
                last_error = e
                if attempt < self._max_retries:
                    wait = 2 ** attempt  # 1s, 2s
                    logger.warning(
                        "LLM arbiter attempt %d/%d failed: %s, retrying in %ds",
                        attempt + 1, self._max_retries + 1, e, wait,
                    )
                    time.sleep(wait)

        logger.error("LLM arbiter all retries failed: %s", last_error)
        return [
            {"verdict": "uncertain", "confidence": 0.0, "reason": "API 调用失败"}
        ] * len(skill_pairs)

    def _build_prompt(
        self, skill_pairs: list[tuple[object, object]]
    ) -> str:
        """构建批量判断 prompt."""
        lines = [
            f"你是一个技能相似度判定专家。请判断以下 {len(skill_pairs)} 对技能的关系。",
            "",
            "关系定义：",
            '- "duplicate" = 两个技能做完全相同的事，可以合并',
            '- "related" = 两个技能有重叠但不完全相同',
            '- "distinct" = 两个技能做不同的事',
            "",
        ]

        for i, (a, b) in enumerate(skill_pairs, start=1):
            name_a = getattr(a, "name", "?")
            name_b = getattr(b, "name", "?")
            instr_a = getattr(a, "instructions", "")[:300]
            instr_b = getattr(b, "instructions", "")[:300]
            desc_a = getattr(a, "description", "")[:150]
            desc_b = getattr(b, "description", "")[:150]

            lines.append(f"技能对 #{i}:")
            lines.append(f"  技能A [{name_a}]: {desc_a}")
            lines.append(f"    指令摘要: {instr_a}")
            lines.append(f"  技能B [{name_b}]: {desc_b}")
            lines.append(f"    指令摘要: {instr_b}")
            lines.append("")

        lines.append("返回 JSON 数组（严格格式，无 markdown 代码块包裹）：")
        lines.append(
            '[{"pair_index": 1, "verdict": "duplicate", "confidence": 0.95, '
            '"reason": "功能完全相同"}, ...]'
        )
        return "\n".join(lines)

    def _parse_response(
        self, content: str, expected_count: int
    ) -> list[dict[str, object]]:
        """解析 LLM 响应为结构化列表."""
        import re

        # 策略 1: 直接 json.loads
        cleaned = content.strip()
        m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", cleaned, re.DOTALL)
        if m:
            cleaned = m.group(1).strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return self._normalize_results(parsed, expected_count)
        except json.JSONDecodeError:
            pass

        # 策略 2: 正则提取数组
        m = re.search(r"\[.*\]", content, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, list):
                    return self._normalize_results(parsed, expected_count)
            except json.JSONDecodeError:
                pass

        # 策略 3: 降级 — 全部返回 uncertainty
        logger.warning("Failed to parse LLM adjudication response: %s", content[:200])
        return [
            {"verdict": "uncertain", "confidence": 0.0, "reason": "解析失败"}
        ] * expected_count

    @staticmethod
    def _normalize_results(
        raw: list[dict[str, object]], expected_count: int
    ) -> list[dict[str, object]]:
        """规范化结果列表，确保长度匹配."""
        results: list[dict[str, object]] = []
        for i in range(expected_count):
            if i < len(raw):
                entry = raw[i]
                verdict = str(entry.get("verdict", "uncertain"))
                if verdict not in ("duplicate", "related", "distinct"):
                    verdict = "uncertain"
                try:
                    confidence = float(entry.get("confidence", 0.0))
                except (ValueError, TypeError):
                    confidence = 0.0
                results.append({
                    "verdict": verdict,
                    "confidence": max(0.0, min(1.0, confidence)),
                    "reason": str(entry.get("reason", "")),
                })
            else:
                results.append({
                    "verdict": "uncertain",
                    "confidence": 0.0,
                    "reason": "结果数量不足",
                })
        return results

    # ---- 缓存持久化 ----

    def _load_cache(self) -> None:
        """从 JSON 文件加载缓存."""
        if not self._cache_path.exists():
            return
        try:
            with open(self._cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            count = 0
            for key, entry in data.items():
                if isinstance(entry, dict) and "verdict" in entry:
                    self._cache[key] = entry
                    count += 1
            logger.info("Loaded %d LLM adjudication cache entries", count)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load LLM adjudication cache: %s", e)

    def _save_cache(self) -> None:
        """持久化缓存到 JSON 文件（调用方持有锁）."""
        try:
            with open(self._cache_path, "w", encoding="utf-8") as f:
                json.dump(self._cache, f, ensure_ascii=False, indent=2)
        except OSError as e:
            logger.error("Failed to save LLM adjudication cache: %s", e)
