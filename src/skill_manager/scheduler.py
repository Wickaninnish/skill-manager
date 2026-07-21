"""SkillDaemon — 全自动后台守护进程.

启动后循环执行所有技能维护任务：
- 相似度扫描 + 自动合并
- 反馈入队 + 渐进优化
- 遗忘分析 + 渐进压缩

设计原则：
- 零外部依赖：time.sleep + threading.Event + signal + logging
- 零引擎修改：所有引擎通过 get_*() 单例消费
- 防重叠：每个任务有 _running 标志位
- 日志轮转：RotatingFileHandler(10MB, 3份)
- 安全开关：SKILL_DAEMON_AUTO_MERGE / SKILL_DAEMON_AUTO_FORGET
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import signal
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 默认间隔（秒）
DEFAULT_SIMILARITY_INTERVAL = 3600   # 1 小时
DEFAULT_OPTIMIZE_INTERVAL = 900      # 15 分钟
DEFAULT_FORGET_INTERVAL = 86400       # 24 小时（每天一次）
DEFAULT_LOOP_SLEEP = 60              # 循环检查间隔
DEFAULT_LOG_FILE = "data/daemon.log"

_TRIGGER_SIMILARITY = "data/.trigger_similarity"
_TRIGGER_OPTIMIZE = "data/.trigger_optimize"
_STATUS_FILE = "data/.daemon_status.json"


def get_daemon_status() -> dict[str, object]:
    """读取守护进程健康状态."""
    try:
        if Path(_STATUS_FILE).exists():
            with open(_STATUS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"is_running": False}


class SkillDaemon:
    """全自动后台守护进程.

    使用方式:
        daemon = SkillDaemon()
        daemon.run()  # 阻塞，Ctrl+C 停止
    """

    def __init__(self, intervals: dict[str, int] | None = None) -> None:
        """初始化守护进程.

        Args:
            intervals: 自定义间隔字典 {"similarity": 3600, ...}
                       未提供的键从环境变量读取，回退到默认值
        """
        # 间隔配置
        if intervals is None:
            intervals = {}
        self._similarity_interval = intervals.get(
            "similarity",
            self._resolve_int("SKILL_DAEMON_SIMILARITY_INTERVAL", DEFAULT_SIMILARITY_INTERVAL),
        )
        self._optimize_interval = intervals.get(
            "optimize",
            self._resolve_int("SKILL_DAEMON_OPTIMIZE_INTERVAL", DEFAULT_OPTIMIZE_INTERVAL),
        )
        self._forget_interval = intervals.get(
            "forget",
            self._resolve_int("SKILL_DAEMON_FORGET_INTERVAL", DEFAULT_FORGET_INTERVAL),
        )
        self._skill_miner_interval = intervals.get(
            "skill_miner",
            self._resolve_int("SKILL_DAEMON_SKILL_MINER_INTERVAL", 86400),
        )
        self._loop_sleep = intervals.get(
            "loop_sleep",
            self._resolve_int("SKILL_DAEMON_LOOP_SLEEP", DEFAULT_LOOP_SLEEP),
        )

        # 安全开关
        self._auto_merge = os.environ.get("SKILL_DAEMON_AUTO_MERGE", "false").lower() == "true"
        self._auto_forget = os.environ.get("SKILL_DAEMON_AUTO_FORGET", "false").lower() == "true"

        # 上次执行时间戳
        self._last_similarity_at = 0.0
        self._last_optimize_at = 0.0
        self._last_forget_at = 0.0
        self._last_skill_miner_at = 0.0

        # 防重叠标志
        self._similarity_running = False
        self._optimize_running = False
        self._forget_running = False
        self._skill_miner_running = False

        # 停止信号
        self._stop_event = threading.Event()

        # 事件驱动触发器
        self._trigger_file = Path(_TRIGGER_SIMILARITY)
        self._optimize_trigger_file = Path(_TRIGGER_OPTIMIZE)

        # 日志配置
        self._setup_logging()

    # ---- 公开 API ----

    def run(self) -> None:
        """启动守护进程主循环（阻塞直到收到停止信号）."""
        self._register_signals()

        logger.info(
            "Daemon starting: similarity=%ds optimize=%ds forget=%ds sleep=%ds "
            "auto_merge=%s auto_forget=%s",
            self._similarity_interval,
            self._optimize_interval,
            self._forget_interval,
            self._loop_sleep,
            self._auto_merge,
            self._auto_forget,
        )

        try:
            while not self._stop_event.is_set():
                self._tick_all()
                self._stop_event.wait(timeout=self._loop_sleep)
        except KeyboardInterrupt:
            pass
        finally:
            logger.info("Daemon stopped")

    def stop(self) -> None:
        """发送停止信号."""
        self._stop_event.set()

    # ---- 内部: 主循环 ----

    def _tick_all(self) -> None:
        """检查所有任务是否到期并执行."""
        now = time.time()

        if not self._similarity_running and (
            (now - self._last_similarity_at) >= self._similarity_interval
            or self._trigger_file.exists()
        ):
            self._similarity_running = True
            try:
                self._tick_similarity()
                self._last_similarity_at = now
            finally:
                self._similarity_running = False

        if not self._optimize_running and self._optimize_trigger_file.exists():
            self._optimize_running = True
            try:
                self._tick_optimize()
                self._last_optimize_at = now
            finally:
                self._optimize_running = False

        if not self._forget_running and (now - self._last_forget_at) >= self._forget_interval:
            self._forget_running = True
            try:
                self._tick_forget()
                self._last_forget_at = now
            finally:
                self._forget_running = False

        if not self._skill_miner_running and (now - self._last_skill_miner_at) >= self._skill_miner_interval:
            self._skill_miner_running = True
            try:
                self._tick_skill_miner()
                self._last_skill_miner_at = now
            finally:
                self._skill_miner_running = False

        self._write_status()

    def _write_status(self) -> None:
        """将状态写入 JSON，供 CLI daemon-status 读取."""
        try:
            from skill_manager.usage.engine import get_evolution_engine
            
            evolution = get_evolution_engine()
            
            # 统计 AB gate 的 fail-closed 错误次数
            fail_open_count = 0
            if Path("data/merge_optimize/ab_gate_log.jsonl").exists():
                with open("data/merge_optimize/ab_gate_log.jsonl", "r", encoding="utf-8") as f:
                    for line in f:
                        if "fail-closed" in line:
                            fail_open_count += 1
            
            import datetime
            def ts_to_str(ts: float) -> str:
                return datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S') if ts > 0 else "Never"

            status = {
                "is_running": not self._stop_event.is_set(),
                "last_similarity_at": ts_to_str(self._last_similarity_at),
                "last_optimize_at": ts_to_str(self._last_optimize_at),
                "last_forget_at": ts_to_str(self._last_forget_at),
                "ab_gate_fail_open_count": fail_open_count,
                "evolution_queue_size": len(evolution._queue),
                "timestamp": datetime.datetime.now().isoformat()
            }
            Path(_STATUS_FILE).parent.mkdir(parents=True, exist_ok=True)
            with open(_STATUS_FILE, "w", encoding="utf-8") as f:
                json.dump(status, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug(f"Failed to write daemon status: {e}")

    # ---- 内部: 任务实现 ----

    def _tick_similarity(self) -> None:
        """相似度扫描 + 自动合并."""
        try:
            from skill_manager.similarity.detector import get_similarity_detector

            detector = get_similarity_detector()
            report = detector.scan_all(threshold=0.5, top_n=30)

            # 扫描完成后清除触发器
            try:
                self._trigger_file.unlink(missing_ok=True)
            except Exception:
                pass

            logger.info(
                "Similarity scan: %d skills, %d pairs, %d suggestions",
                report.total_skills,
                report.total_pairs_compared,
                len(report.suggestions),
            )

            if not report.suggestions:
                return

            if not self._auto_merge:
                for sug in report.suggestions[:5]:
                    logger.info(
                        "Merge candidate (auto_merge=false): %s %s → %s",
                        sug.strategy,
                        sug.keep_skill_id,
                        sug.deprecate_skill_id,
                    )
                return

            from skill_manager.merge_optimize.merger import get_merge_engine

            merger = get_merge_engine()
            # 仅自动执行高置信度的 keep_high_performer
            high_conf = [
                s for s in report.suggestions
                if s.strategy == "keep_high_performer"
                and s.pair.final_score >= 0.7
            ]

            if high_conf:
                results = merger.execute_all(high_conf)
                changed_ids = {
                    skill_id
                    for result in results if result.success
                    for skill_id in result.version_changes
                }
                if changed_ids:
                    from skill_manager.adapters.registry import get_adapter_registry
                    from skill_manager.skill.persistence import persist_skills
                    from skill_manager.skill.registry import get_skill_registry

                    registry = get_skill_registry()
                    changed = [
                        skill for skill_id in changed_ids
                        if (skill := registry.get_by_id(skill_id)) is not None
                    ]
                    published = persist_skills(
                        changed,
                        get_adapter_registry(),
                        operation="daemon-auto-merge",
                    )
                    if not published.success:
                        registry.reload()
                        raise RuntimeError(published.error or "Auto-merge publication failed")
                    registry.reload()
                success = sum(1 for r in results if r.success)
                logger.info(
                    "Auto-merge: %d executed, %d success, %d failed",
                    len(high_conf), success, len(results) - success,
                )
            else:
                logger.info("Auto-merge: no high-confidence candidates")

        except Exception:
            logger.exception("Similarity scan failed")

    def _tick_optimize(self) -> None:
        """反馈入队 + 渐进优化."""
        try:
            # 优化完成后清除触发器
            try:
                self._optimize_trigger_file.unlink(missing_ok=True)
            except Exception:
                pass

            from skill_manager.usage.engine import get_evolution_engine

            engine = get_evolution_engine()
            added = engine.check_and_enqueue()
            if added > 0:
                logger.info("Optimize: %d new enqueued", added)

            from skill_manager.merge_optimize.optimizer import get_skill_optimizer

            optimizer = get_skill_optimizer()
            result = optimizer.optimize_next()

            if result is not None and result.accepted:
                from skill_manager.adapters.registry import get_adapter_registry
                from skill_manager.skill.persistence import persist_skills
                from skill_manager.skill.registry import get_skill_registry

                registry = get_skill_registry()
                skill = registry.get_by_id(result.skill_id)
                published = persist_skills(
                    [skill] if skill is not None else [],
                    get_adapter_registry(),
                    operation="daemon-optimize",
                )
                if not published.success:
                    registry.reload()
                    raise RuntimeError(published.error or "Optimize publication failed")
                registry.reload()
                logger.info(
                    "Optimized: %s [%s] v%d→v%d: %s",
                    result.skill_id,
                    result.dimension,
                    result.before_version,
                    result.after_version,
                    result.changes_summary,
                )
            elif result is not None:
                logger.info("Optimize skipped: %s", result.message)
            else:
                logger.debug("Optimize: queue empty")

        except Exception:
            logger.exception("Optimize failed")

    def _tick_forget(self) -> None:
        """遗忘分析 + 渐进压缩."""
        try:
            from skill_manager.forgetting.engine import get_forgetting_engine

            engine = get_forgetting_engine()
            report = engine.analyze_all()

            candidates = [d for d in report.candidates if d.should_compress]
            logger.info(
                "Forget scan: %d skills, %d candidates, %d protected",
                report.total_skills,
                len(candidates),
                report.skipped_protected,
            )

            if not candidates:
                return

            if not self._auto_forget:
                for c in candidates[:5]:
                    logger.info(
                        "Forget candidate (auto_forget=false): %s %s→%s",
                        c.skill_name or c.skill_id,
                        c.current_layer.value,
                        c.recommended_layer.value,
                    )
                return

            records = engine.execute(candidates)
            from skill_manager.adapters.registry import get_adapter_registry
            from skill_manager.skill.persistence import persist_skills
            from skill_manager.skill.registry import get_skill_registry

            registry = get_skill_registry()
            changed = [
                skill
                for record in records
                if (skill := registry.get_by_id(str(record.get("skill_id", "")))) is not None
            ]
            published = persist_skills(
                changed,
                get_adapter_registry(),
                operation="daemon-auto-forget",
            )
            if not published.success:
                registry.reload()
                raise RuntimeError(published.error or "Forget publication failed")
            registry.reload()
            logger.info(
                "Auto-forget: %d compressed",
                len(records),
            )
            for r in records:
                logger.info(
                    "  %s: %s → %s (v%d)",
                    r.get("skill_id"),
                    r.get("from_layer"),
                    r.get("to_layer"),
                    r.get("backup_version", 0),
                )

        except Exception:
            logger.exception("Forget scan failed")

    def _tick_skill_miner(self) -> None:
        """技能挖掘：从使用日志发现高频候选."""
        try:
            from skill_manager.usage.skill_miner import get_skill_miner

            miner = get_skill_miner()
            candidates = miner.scan()
            if candidates:
                count = miner.persist(candidates)
                logger.info("Skill miner: %d candidates persisted", count)
            else:
                logger.debug("Skill miner: no candidates found")
        except Exception:
            logger.exception("Skill miner failed")

    # ---- 内部: 辅助 ----

    def _setup_logging(self) -> None:
        """配置日志：文件轮转 + 控制台 ERROR."""
        log_file = os.environ.get("SKILL_DAEMON_LOG_FILE", DEFAULT_LOG_FILE)
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # 根 logger 配置
        root = logging.getLogger()
        root.setLevel(logging.INFO)

        # 清除已有 handler（避免重复）
        root.handlers.clear()

        # 文件 handler（轮转：10MB × 3）
        file_handler = logging.handlers.RotatingFileHandler(
            log_path,
            maxBytes=10 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        root.addHandler(file_handler)

        # 控制台 handler（仅 ERROR）
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.ERROR)
        console_handler.setFormatter(logging.Formatter(
            "[%(levelname)s] %(message)s"
        ))
        root.addHandler(console_handler)

    def _register_signals(self) -> None:
        """注册优雅退出信号."""
        def _handler(signum, frame):
            logger.info("Received signal %d, shutting down...", signum)
            self._stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handler)
            except (ValueError, AttributeError):
                pass  # Windows 不支持 SIGTERM，主线程不允许 SIGINT

    @staticmethod
    def _resolve_int(env_key: str, default: int) -> int:
        """解析环境变量整数."""
        val = os.environ.get(env_key)
        if val is not None:
            try:
                return int(val)
            except ValueError:
                pass
        return default

    # ---- 事件驱动触发器 ----

    def trigger_similarity_scan(self) -> None:
        """触发一次即时相似度扫描（实例方法）."""
        self._trigger_file.parent.mkdir(parents=True, exist_ok=True)
        self._trigger_file.write_text("", encoding="utf-8")
        logger.info("Similarity scan triggered (event-driven)")

    @staticmethod
    def signal_similarity_scan() -> None:
        """触发一次即时相似度扫描（静态方法，供 CLI 调用）."""
        trigger = Path(_TRIGGER_SIMILARITY)
        trigger.parent.mkdir(parents=True, exist_ok=True)
        trigger.write_text("", encoding="utf-8")

    @staticmethod
    def signal_optimize() -> None:
        """触发一次即时进化优化（静态方法，供引擎事件驱动调用）."""
        trigger = Path(_TRIGGER_OPTIMIZE)
        trigger.parent.mkdir(parents=True, exist_ok=True)
        trigger.write_text("", encoding="utf-8")


def run_daemon(intervals: dict[str, int] | None = None) -> None:
    """启动守护进程（便捷入口）."""
    SkillDaemon(intervals=intervals).run()
