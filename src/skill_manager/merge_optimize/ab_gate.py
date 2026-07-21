"""A/B 门控 — DSPy 优化结果验证.

可选后端，使用 httpx 批量 LLM 评估决定是否接受优化。
摹仿 similarity/llm_adjudicator.py 的惰性加载 + 持久化缓存模式。

仅在 `pip install httpx` + 配置 API key + 设置 SKILL_AB_GATE_ENABLED=true 后生效。

统计学改进（P1）：
- Wilson lower bound 代替原始 win_rate，解决 10 轮小样本统计功效不足
- Fail-closed：LLM/网络失败时默认不接受优化，防止优化裸奔
- 候选位置随机化：50% 概率交换 A/B 顺序，消除位置偏差（Shi et al. ACL 2025）
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = "data/merge_optimize"
DEFAULT_CACHE_FILE = "ab_gate_cache.json"
DEFAULT_LOG_FILE = "ab_gate_log.jsonl"
DEFAULT_ROUNDS = 10
DEFAULT_THRESHOLD = 0.5
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_RETRIES = 1


def wilson_lower_bound(successes: int, n: int, confidence: float = 0.95) -> float:
    """计算二项分布的 Wilson score lower bound.

    比原始 win_rate 在小样本（n<30）下更保守，避免将随机结果误判为显著优势。

    Args:
        successes: 成功次数（optimized 胜的轮数）
        n: 总试验次数
        confidence: 置信水平（默认 0.95）

    Returns:
        Wilson lower bound，范围 [0, 1]

    References:
        Wilson, E.B. (1927). Probable inference, the law of succession,
        and statistical inference. JASA 22(158):209-212.
    """
    if n == 0:
        return 0.0
    # z 值对应置信水平（0.95 → z≈1.96，0.90 → z≈1.645）
    z_map = {0.90: 1.645, 0.95: 1.96, 0.99: 2.576}
    z = z_map.get(confidence, 1.96)
    p_hat = successes / n
    denominator = 1 + z * z / n
    centre = p_hat + z * z / (2 * n)
    margin = z * math.sqrt(p_hat * (1 - p_hat) / n + z * z / (4 * n * n))
    return (centre - margin) / denominator


class ABGate:
    """可选的 A/B 门控 — 批量 LLM 评估决定是否接受 DSPy 优化.

    特性：
    - 一次 LLM 调用评估 N 轮（默认 10 轮）
    - content_hash 持久化缓存，避免重复评估
    - JSONL 审计日志记录所有评估结果
    - 双重检查锁线程安全
    - fail-closed：LLM 不可用或解析失败时默认拒绝（不让优化裸奔）
    - 候选位置随机化：消除固定"原版在前"的位置偏差
    """

    def __init__(
        self,
        model_name: str | None = None,
        cache_dir: str | Path | None = None,
        rounds: int | None = None,
        threshold: float | None = None,
        timeout: int | None = None,
    ) -> None:
        self._model = model_name or os.environ.get(
            "SKILL_AB_GATE_MODEL", DEFAULT_MODEL
        )
        self._rounds = rounds or int(
            os.environ.get("SKILL_AB_GATE_ROUNDS", str(DEFAULT_ROUNDS))
        )
        self._threshold = threshold or float(
            os.environ.get("SKILL_AB_GATE_THRESHOLD", str(DEFAULT_THRESHOLD))
        )
        self._timeout = timeout or int(
            os.environ.get("SKILL_LLM_TIMEOUT", str(DEFAULT_TIMEOUT))
        )
        self._max_retries = DEFAULT_MAX_RETRIES
        self._api_key = os.environ.get("SKILL_LLM_API_KEY") or os.environ.get(
            "OPENAI_API_KEY", ""
        )
        self._api_url = os.environ.get("SKILL_LLM_API_URL") or os.environ.get(
            "OPENAI_BASE_URL", "https://api.openai.com/v1"
        )
        self._lock = threading.Lock()
        self._client: Optional[object] = None

        self._enabled_flag = os.environ.get(
            "SKILL_AB_GATE_ENABLED", "false"
        ).lower() == "true"

        # 缓存
        if cache_dir is None:
            cache_dir = os.environ.get("SKILL_LLM_CACHE_DIR", DEFAULT_CACHE_DIR)
        self._cache_dir = Path(cache_dir)
        self._cache_path = self._cache_dir / DEFAULT_CACHE_FILE
        self._log_path = self._cache_dir / DEFAULT_LOG_FILE
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, dict[str, object]] = {}
        self._load_cache()

        # 检查 httpx
        self._httpx_available = False
        try:
            import httpx  # noqa: F401
            self._httpx_available = True
        except ImportError:
            logger.info("AB Gate: httpx not installed, gate will be disabled")
            self._enabled_flag = False

    # ---- 公开 API ----

    @property
    def enabled(self) -> bool:
        """A/B 门控是否可用."""
        return self._enabled_flag and self._httpx_available and bool(self._api_key)

    def evaluate(
        self,
        original_text: str,
        optimized_text: str,
        skill_id: str,
        dimension: str,
    ) -> dict[str, object]:
        """评估优化结果.

        Args:
            original_text: 原版技能的关键文本（instructions）
            optimized_text: 优化版技能的关键文本
            skill_id: 技能 ID（用于缓存键和日志）
            dimension: 优化维度

        Returns:
            {"passed": bool, "win_rate": float, "rounds": int,
             "optimized_wins": int, "original_wins": int, "ties": int,
             "message": str, "cached": bool}
        """
        if not self.enabled:
            return {
                "passed": False, "win_rate": 0.0, "rounds": 0,
                "optimized_wins": 0, "original_wins": 0, "ties": 0,
                "message": "A/B gate disabled, skipping optimization", "cached": False,
                "wilson_lb": 0.0,
            }

        cache_key = self._make_cache_key(original_text, optimized_text, dimension)
        with self._lock:
            if cache_key in self._cache:
                entry = self._cache[cache_key]
                return {
                    "passed": bool(entry.get("passed", True)),
                    "win_rate": float(entry.get("win_rate", 1.0)),
                    "rounds": int(entry.get("rounds", 0)),
                    "optimized_wins": int(entry.get("optimized_wins", 0)),
                    "original_wins": int(entry.get("original_wins", 0)),
                    "ties": int(entry.get("ties", 0)),
                    "message": str(entry.get("message", "")),
                    "cached": True,
                }

        result = self._call_llm(original_text, optimized_text, dimension)

        # [P1 Statistical] Wilson lower bound 判定，比原始 win_rate 在小样本下更保守
        wins = int(result.get("optimized_wins", 0))
        rounds = int(result.get("rounds", 0))
        wilson_lb = wilson_lower_bound(wins, rounds, confidence=0.95)
        # 使用 Wilson lower bound 而不是原始 win_rate 与阈值比较
        passed = wilson_lb > self._threshold

        result["wilson_lb"] = round(wilson_lb, 4)

        with self._lock:
            self._cache[cache_key] = {
                "passed": passed,
                "win_rate": result["win_rate"],
                "wilson_lb": result["wilson_lb"],
                "rounds": result["rounds"],
                "optimized_wins": result["optimized_wins"],
                "original_wins": result["original_wins"],
                "ties": result["ties"],
                "message": result["message"],
            }
            self._save_cache()
        self._append_log(skill_id, dimension, passed, result)

        if "fail-closed" in str(result.get("message", "")):
            self._check_alert()

        return {**result, "passed": passed, "cached": False}

    def _check_alert(self) -> None:
        """[P2 Alerting] 检查 fail-closed 错误次数是否超限，超限则发出 WARNING 级别日志报警."""
        try:
            count = 0
            if self._log_path.exists():
                with open(self._log_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if "fail-closed" in line:
                            count += 1
            if count >= 5:
                logger.warning(
                    "AB Gate Alert: Accumulated fail-closed errors reached %d (>=5). "
                    "Please check LLM API connectivity and quota.", count
                )
        except Exception as e:
            logger.error("Failed to check AB gate alerts: %s", e)

    def invalidate_cache(self) -> None:
        """清除全部缓存."""
        with self._lock:
            self._cache.clear()
            self._save_cache()

    # ---- 内部方法 ----

    def _make_cache_key(
        self, original_text: str, optimized_text: str, dimension: str
    ) -> str:
        h1 = hashlib.sha256(original_text.encode()).hexdigest()[:16]
        h2 = hashlib.sha256(optimized_text.encode()).hexdigest()[:16]
        return hashlib.sha256(
            f"{h1}:{h2}:{dimension}:{self._rounds}".encode()
        ).hexdigest()

    def _ensure_client(self) -> None:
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
            logger.info("AB Gate client initialized: %s", self._model)

    def _call_llm(
        self, original_text: str, optimized_text: str, dimension: str
    ) -> dict[str, object]:
        self._ensure_client()

        # [P1 Bias] 随机化候选顺序，消除固定"原版在前"的位置偏差（Shi et al. ACL 2025）
        swapped = random.random() < 0.5
        if swapped:
            prompt = self._build_prompt(optimized_text, original_text, dimension, swapped=True)
        else:
            prompt = self._build_prompt(original_text, optimized_text, dimension, swapped=False)

        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": "你是一个技能质量评估专家。只返回 JSON，无其他内容。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 800,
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
                return self._parse_response(content, swapped=swapped)
            except Exception as e:
                last_error = e
                if attempt < self._max_retries:
                    time.sleep(2)

        # [P1 Safety] Fail-closed：LLM 调用失败时默认不接受优化（不让优化裸奔）
        logger.warning(
            "AB Gate LLM call failed after %d retries: %s. "
            "Fail-closed: rejecting optimization (using original skill).",
            self._max_retries + 1, last_error,
        )
        return {
            "win_rate": 0.0, "rounds": 0, "optimized_wins": 0,
            "original_wins": 0, "ties": 0,
            "message": f"LLM unavailable, gate fail-closed, using original: {last_error}",
        }

    def _build_prompt(
        self, slot_a_text: str, slot_b_text: str, dimension: str,
        swapped: bool = False,
    ) -> str:
        """构建评估 prompt.

        Args:
            slot_a_text: 放在 A 位置的文本（可能是 original 或 optimized，取决于 swapped）
            slot_b_text: 放在 B 位置的文本
            dimension: 评估维度
            swapped: True 表示 A=优化版/B=原版，False 表示 A=原版/B=优化版

        Notes:
            [P1 Bias] 通过随机化 slot 顺序消除位置偏差（Shi et al. ACL 2025）。
            winner 字段始终使用 A/B 标签，在 _parse_response 中还原为
            original/optimized。
        """
        trunc_a = slot_a_text[:2000]
        trunc_b = slot_b_text[:2000]

        criteria = {
            "instructions": "clarity（清晰度）、actionability（可操作性）、structure（结构）",
            "triggers": "coverage（覆盖面）、diversity（多样性）、precision（精确性）",
            "description": "accuracy（准确性）、brevity（简洁性）、completeness（完整性）",
            "examples": "diversity（多样性）、realism（真实性）、relevance（相关性）",
        }
        dim_criteria = criteria.get(dimension, "整体质量")

        return (
            f"请对以下技能的 {dimension} 维度进行 {self._rounds} 轮独立评估，"
            f"每轮从不同角度判断版本A和版本B哪个更好。\n\n"
            f"评估标准: {dim_criteria}\n\n"
            f"=== 版本A ===\n{trunc_a}\n\n"
            f"=== 版本B ===\n{trunc_b}\n\n"
            f"请返回 JSON 对象（严格格式，无 markdown 代码块包裹）：\n"
            f'{{"rounds": [\n'
            f'  {{"round": 1, "winner": "A|B|tie", '
            f'"confidence": 0.85, "reason": "简短理由"}},\n'
            f'  ...\n'
            f']}}'
        )

    def _parse_response(self, content: str, swapped: bool = False) -> dict[str, object]:
        """解析 LLM 返回的评估结果，并将 A/B 标签还原为 original/optimized.

        Args:
            content: LLM 响应内容
            swapped: 若为 True，则 A=优化版/B=原版，需要翻转 winner 映射
        """
        import re

        cleaned = content.strip()
        m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", cleaned, re.DOTALL)
        if m:
            cleaned = m.group(1).strip()

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", content, re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group(0))
                except json.JSONDecodeError:
                    # [P1 Safety] Fail-closed：JSON 解析失败时拒绝优化
                    return self._fallback_result("JSON 解析失败")
            else:
                return self._fallback_result("JSON 解析失败")

        if not isinstance(data, dict) or "rounds" not in data:
            return self._fallback_result("缺少 rounds 字段")

        rounds_list = data.get("rounds", [])
        if not isinstance(rounds_list, list) or not rounds_list:
            return self._fallback_result("rounds 为空")

        optimized_wins = 0
        original_wins = 0
        ties = 0
        total = len(rounds_list)

        for r in rounds_list:
            raw_winner = str(r.get("winner", "tie")).strip().lower()
            # [P1 Bias] 根据 swapped 标志将 A/B 标签还原为 original/optimized
            if raw_winner in ("a", "optimized"):
                # 若未交换：A=原版→original_wins；若已交换：A=优化版→optimized_wins
                if swapped:
                    optimized_wins += 1
                else:
                    original_wins += 1
            elif raw_winner in ("b", "original"):
                if swapped:
                    original_wins += 1
                else:
                    optimized_wins += 1
            else:
                ties += 1

        win_rate = optimized_wins / max(total, 1)

        return {
            "win_rate": round(win_rate, 2),
            "rounds": total,
            "optimized_wins": optimized_wins,
            "original_wins": original_wins,
            "ties": ties,
            "message": (
                f"优化版 {optimized_wins}/{total} 胜 (胜率 {win_rate:.0%}), "
                f"原版 {original_wins} 胜, {ties} 平"
            ),
        }

    def _fallback_result(self, reason: str) -> dict[str, object]:
        """[P1 Safety] Fail-closed 回退结果：默认不接受优化."""
        logger.warning("AB Gate fallback (fail-closed): %s", reason)
        return {
            "win_rate": 0.0, "rounds": 0, "optimized_wins": 0,
            "original_wins": 0, "ties": 0,
            "message": f"解析失败，拒绝优化 (fail-closed): {reason}",
        }

    # ---- 缓存持久化 ----

    def _load_cache(self) -> None:
        if not self._cache_path.exists():
            return
        try:
            with open(self._cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            count = 0
            for key, entry in data.items():
                if isinstance(entry, dict) and "passed" in entry:
                    self._cache[key] = entry
                    count += 1
            logger.info("Loaded %d AB Gate cache entries", count)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load AB Gate cache: %s", e)

    def _save_cache(self) -> None:
        try:
            with open(self._cache_path, "w", encoding="utf-8") as f:
                json.dump(self._cache, f, ensure_ascii=False, indent=2)
        except OSError as e:
            logger.error("Failed to save AB Gate cache: %s", e)

    def _append_log(
        self,
        skill_id: str,
        dimension: str,
        passed: bool,
        result: dict[str, object],
    ) -> None:
        entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "skill_id": skill_id,
            "dimension": dimension,
            "passed": passed,
            "win_rate": result.get("win_rate", 0.0),
            "wilson_lb": result.get("wilson_lb", 0.0),
            "rounds": result.get("rounds", 0),
            "optimized_wins": result.get("optimized_wins", 0),
            "original_wins": result.get("original_wins", 0),
            "ties": result.get("ties", 0),
            "message": result.get("message", ""),
        }
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
        except OSError as e:
            logger.error("Failed to write AB Gate log: %s", e)
