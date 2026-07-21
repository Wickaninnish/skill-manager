"""优化与遗忘页面：优化队列 / 运行优化 + 遗忘候选 / 压缩 / 恢复 / 日志."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from skill_manager.gui import services as svc
from skill_manager.gui.ui import page_header, section_label

_FORGET_KEY = "forget_report"


def render() -> None:
    active_count = len(svc.skill_ids(include_deprecated=False))
    page_header(
        "OPS / 05 · EVOLUTION",
        "优化与遗忘",
        "根据运行反馈演进技能指令，并通过渐进压缩控制低价值内容的长期维护成本。",
        status=f"{active_count} 项活跃技能",
        tone="warning" if active_count else "neutral",
    )

    tab_opt, tab_forget = st.tabs(["01 指令优化", "02 遗忘压缩"])

    with tab_opt:
        _render_optimize()

    with tab_forget:
        _render_forget()


# ------------------------------------------------------------
# 优化
# ------------------------------------------------------------


def _render_optimize() -> None:
    with st.container(border=True):
        st.caption("FEEDBACK INTAKE · correction 信号达到阈值后进入队列")
        if st.button("扫描反馈并更新队列", use_container_width=True):
            added = svc.optimize_check_and_enqueue()
            st.success(f"新增 {added} 个技能到优化队列" if added else "无新增入队技能")

    queue = svc.optimize_queue()
    if queue:
        section_label(f"等待优化 · {len(queue)}")
        st.dataframe(
            pd.DataFrame(queue),
            use_container_width=True,
            hide_index=True,
            height=min(360, 44 + len(queue) * 35),
        )
    else:
        st.info("优化队列为空。可对技能标记 correction 反馈后再扫描入队。")

    ids = svc.skill_ids(include_deprecated=False)
    if not ids:
        return
    section_label("优化工作台")
    with st.container(border=True):
        sc1, sc2 = st.columns([2, 1])
        sid = sc1.selectbox("选择技能", ids, key="opt_sid")
        use_llm = sc2.checkbox(
            "使用 LLM (DSPy) 增强",
            value=False,
            key="opt_llm",
            help="DSPy 不可用时自动回退到规则优化",
        )

    preview_col, run_col = st.columns(2)
    if preview_col.button("生成优化预览", use_container_width=True):
        preview = svc.preview_optimize(sid)
        st.caption(f"维度: {preview['dimension']} · {preview['diff_summary']}")
        pc1, pc2 = st.columns(2)
        with pc1.container(border=True):
            st.caption("BEFORE · 原始指令")
            st.code(preview["original_text"] or "(空)")
        with pc2.container(border=True):
            st.caption("AFTER · 优化预览")
            st.code(preview["optimized_text"] or "(空)")

    if run_col.button("执行技能优化", type="primary", use_container_width=True):
        result = svc.run_optimize(sid, use_llm=use_llm)
        if result["ok"]:
            st.success(
                f"{result['message']}（{result['dimension']} "
                f"v{result['before_version']}→v{result['after_version']}）"
            )
            st.caption(result["changes_summary"])
        else:
            st.warning(result["message"])


# ------------------------------------------------------------
# 遗忘
# ------------------------------------------------------------

_LAYERS = ["compact", "summary", "mvsr"]


def _render_forget() -> None:
    with st.container(border=True):
        st.caption("RETENTION ANALYSIS · importance=10 的技能始终受到保护")
        if st.button("分析遗忘候选", use_container_width=True):
            st.session_state[_FORGET_KEY] = svc.run_forget_analyze()

    report = st.session_state.get(_FORGET_KEY)
    if report is not None:
        fm1, fm2, fm3 = st.columns(3)
        fm1.metric("已扫描", report["total_skills"])
        fm2.metric("受保护", report["skipped_protected"])
        fm3.metric("压缩候选", len(report["rows"]))
        if report["rows"]:
            st.dataframe(
                pd.DataFrame(report["rows"]),
                use_container_width=True,
                hide_index=True,
                height=min(420, 44 + len(report["rows"]) * 35),
                column_config={
                    "评分": st.column_config.ProgressColumn(
                        "评分", min_value=0, max_value=100, format="%.1f"
                    ),
                    "冷却中": st.column_config.CheckboxColumn("冷却"),
                },
            )
        else:
            st.success("无需要压缩的技能。")

    ids = svc.skill_ids(include_deprecated=True)
    if not ids:
        return

    section_label("压缩与恢复控制")
    c1, c2 = st.columns(2)
    layer_labels = {
        "full": "完整 · full",
        "compact": "紧凑 · compact",
        "summary": "摘要 · summary",
        "mvsr": "最小可行记录 · mvsr",
    }

    # 压缩
    with c1:
        with st.container(border=True):
            st.subheader("压缩技能")
            st.caption("先预览，再将技能降至指定信息层级")
            sid = st.selectbox("技能", ids, key="forget_sid")
            layer = st.selectbox(
                "目标层",
                _LAYERS,
                format_func=layer_labels.__getitem__,
                key="forget_layer",
            )
            if st.button("预览压缩效果", use_container_width=True):
                res = svc.forget_preview(sid, layer)
                if res["ok"]:
                    st.code(res["text"])
                else:
                    st.error(res["error"])
            if st.button("执行压缩", type="primary", use_container_width=True):
                res = svc.execute_forget(sid, layer)
                (st.success if res["ok"] else st.error)(res["message"])

    # 恢复
    with c2:
        with st.container(border=True):
            st.subheader("恢复技能")
            st.caption("从版本历史恢复到更完整的信息层级")
            rsid = st.selectbox("技能", ids, key="restore_sid")
            to_layer = st.selectbox(
                "恢复到",
                ["full", "compact", "summary", "mvsr"],
                format_func=layer_labels.__getitem__,
                key="restore_layer",
            )
            if st.button("执行恢复", use_container_width=True):
                res = svc.restore_forget(rsid, to_layer)
                (st.success if res["ok"] else st.error)(res["message"])

    section_label("遗忘审计日志")
    log_rows = svc.forget_log(limit=20)
    if log_rows:
        st.dataframe(
            pd.DataFrame(log_rows),
            use_container_width=True,
            hide_index=True,
            height=min(420, 44 + len(log_rows) * 35),
        )
    else:
        st.info("暂无遗忘操作记录。")
