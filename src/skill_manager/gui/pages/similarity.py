"""相似度与合并页面：扫描 / 合并建议执行 / 两两对比."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from skill_manager.gui import services as svc
from skill_manager.gui.ui import page_header, section_label, status_badge

_REPORT_KEY = "sim_report"


def render() -> None:
    skill_count = len(svc.skill_ids(include_deprecated=True))
    page_header(
        "OPS / 04 · SIMILARITY LAB",
        "相似度与合并",
        "发现重复或互补能力，审阅证据后执行合并；也可以对任意两项技能做定向比较。",
        status=f"{skill_count} 项可分析",
        tone="info" if skill_count >= 2 else "neutral",
    )

    tab_scan, tab_compare = st.tabs(["01 全量扫描", "02 两两对比"])

    with tab_scan:
        _render_scan()

    with tab_compare:
        _render_compare()


def _render_scan() -> None:
    with st.container(border=True):
        st.caption("SCAN PARAMETERS · 阈值越高，结果越严格")
        c1, c2, c3 = st.columns([2, 1, 1])
        threshold = c1.slider("相似度阈值", 0.3, 0.95, 0.5, 0.05, key="sim_threshold")
        top_n = c2.number_input("最多返回", 5, 100, 20, 5, key="sim_topn")
        if c3.button("开始扫描", type="primary", use_container_width=True):
            with st.spinner("正在分析技能相似度..."):
                st.session_state[_REPORT_KEY] = svc.run_similarity_scan(
                    threshold=threshold, top_n=int(top_n)
                )

    report = st.session_state.get(_REPORT_KEY)
    if report is None:
        st.info("点击“开始扫描”检测相似技能对。")
        return

    scan_metrics = st.columns(3)
    scan_metrics[0].metric("已分析技能", report.total_skills)
    scan_metrics[1].metric("比对组合", report.total_pairs_compared)

    pair_rows = svc.pairs_to_rows(report)
    scan_metrics[2].metric("命中相似对", len(pair_rows))
    if pair_rows:
        section_label(f"相似技能对 · {len(pair_rows)}")
        st.dataframe(
            pd.DataFrame(pair_rows),
            use_container_width=True,
            hide_index=True,
            height=min(430, 44 + len(pair_rows) * 35),
            column_config={
                "TF-IDF": st.column_config.ProgressColumn(
                    "TF-IDF", min_value=0.0, max_value=1.0, format="%.2f"
                ),
                "语义": st.column_config.ProgressColumn(
                    "语义", min_value=0.0, max_value=1.0, format="%.2f"
                ),
                "最终分": st.column_config.ProgressColumn(
                    "综合", min_value=0.0, max_value=1.0, format="%.2f"
                ),
            },
        )
    else:
        st.info("未检测到相似技能对。")

    suggestions = report.suggestions
    if not suggestions:
        return

    section_label(f"合并建议 · {len(suggestions)}")
    sug_rows = svc.suggestions_to_rows(report)
    st.dataframe(pd.DataFrame(sug_rows), use_container_width=True, hide_index=True)

    for i, sug in enumerate(suggestions):
        with st.container(border=True):
            cols = st.columns([4, 1])
            cols[0].caption(f"MERGE PROPOSAL #{i + 1:02d}")
            cols[0].markdown(f"**{sug.recommended_action}**")
            if cols[1].button("执行合并", key=f"merge_{i}", use_container_width=True):
                result = svc.execute_merge(sug)
                if result["ok"]:
                    st.success(result["message"])
                else:
                    st.error(result["message"])


def _render_compare() -> None:
    ids = svc.skill_ids(include_deprecated=True)
    if len(ids) < 2:
        st.info("技能数量不足，无法对比。")
        return

    with st.container(border=True):
        st.caption("DIRECT COMPARISON · 从四个维度审视能力重叠")
        c1, c2 = st.columns(2)
        skill_a = c1.selectbox("技能 A", ids, key="cmp_a")
        skill_b = c2.selectbox("技能 B", ids, index=1, key="cmp_b")

    if st.button("运行两两对比", type="primary", use_container_width=True):
        if skill_a == skill_b:
            st.warning("请选择两个不同的技能。")
            return
        res = svc.compare_pair(skill_a, skill_b)
        if not res["ok"]:
            st.error(res.get("error", "对比失败"))
            return
        if not res.get("found"):
            st.warning(res.get("message", "相似度极低"))
            return

        m = st.columns(4)
        m[0].metric("TF-IDF", res["tfidf"])
        m[1].metric("语义", res["semantic"] if res["semantic"] is not None else "-")
        m[2].metric(
            "行为等价", res["behavioral"] if res["behavioral"] is not None else "-"
        )
        m[3].metric("综合得分", res["final"])
        overlap_labels = {
            "full": "完全重叠",
            "partial": "部分重叠",
            "complementary": "互补功能",
            "none": "无显著重叠",
        }
        label = overlap_labels.get(res["overlap_type"], res["overlap_type"])
        tone = "danger" if res["overlap_type"] == "full" else "warning"
        st.markdown(
            status_badge(f"判定 · {label}", tone),
            unsafe_allow_html=True,
        )
