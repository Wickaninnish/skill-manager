"""技能库页面：查看 / 导出 / 评分 / 重要性 / 反馈."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from skill_manager.gui import services as svc
from skill_manager.gui.ui import empty_state, page_header, section_label, status_badge


def render() -> None:
    total = svc.overview_stats()["total"]
    page_header(
        "OPS / 02 · ASSET LIBRARY",
        "技能资产库",
        "查询技能内容与评分信号，维护重要性、反馈记录，并导出到目标 Agent 格式。",
        status=f"{total} 项资产",
        tone="info" if total else "neutral",
    )

    # ---- 过滤区 ----
    formats = ["全部"] + svc.list_formats()
    with st.container(border=True):
        st.caption("ASSET FILTERS · 支持名称、描述与触发条件检索")
        f1, f2, f3 = st.columns([2, 1, 1])
        query = f1.text_input(
            "搜索资产",
            key="skills_query",
            placeholder="输入名称、描述或触发条件",
        ).strip()
        fmt = f2.selectbox("来源格式", formats, key="skills_fmt")
        include_dep = f3.checkbox("显示已废弃", value=False, key="skills_dep")

    rows = svc.list_skills(
        format_filter=None if fmt == "全部" else fmt,
        query=query or None,
        include_deprecated=include_dep,
    )

    if not rows:
        empty_state(
            "FILTER RETURNED 0 RESULTS",
            "没有匹配的技能",
            "调整关键词、来源格式或废弃状态后重试。现有过滤条件不会修改任何资产。",
        )
        return

    st.dataframe(
        pd.DataFrame(rows),
        use_container_width=True,
        hide_index=True,
        height=min(430, 44 + len(rows) * 35),
        column_config={
            "总分": st.column_config.ProgressColumn(
                "质量分", min_value=0, max_value=100, format="%.1f"
            ),
            "重要性": st.column_config.NumberColumn("重要性 / 10", format="%d"),
            "已废弃": st.column_config.CheckboxColumn("废弃"),
        },
    )

    # ---- 详情区 ----
    section_label("资产详情与操作")
    ids = [r["ID"] for r in rows]
    selected = st.selectbox("选择要查看的技能", ids, key="skills_selected")
    detail = svc.skill_detail(selected)
    if detail is None:
        st.error("技能不存在。")
        return

    _render_detail(detail)


def _render_detail(detail: dict) -> None:
    sid = detail["id"]
    title = detail["name"]
    head_left, head_right = st.columns([4, 1])
    head_left.subheader(title)
    head_left.caption(f"ID: {sid} · FORMAT: {detail['source_format'].upper()}")
    head_right.markdown(
        status_badge(
            "已废弃" if detail["deprecated"] else "生效中",
            "danger" if detail["deprecated"] else "success",
        ),
        unsafe_allow_html=True,
    )

    score = detail["score"]
    m = st.columns(5)
    m[0].metric("总分", score["total_score"])
    m[1].metric("频率分", score["freq_score"])
    m[2].metric("时间衰减", score["recency_score"])
    m[3].metric("使用次数", score["usage_count"])
    m[4].metric("重要性", score["importance"])

    with st.container(border=True):
        if detail["description"]:
            st.markdown(f"**能力描述**  \n{detail['description']}")
        if detail["triggers"]:
            st.markdown("**触发条件**  \n" + " · ".join(detail["triggers"]))

    with st.expander("查看完整指令 · INSTRUCTIONS", expanded=False):
        st.markdown(detail["instructions"] or "(空)")
    if detail["examples"]:
        with st.expander(f"运行示例 · {len(detail['examples'])} 组", expanded=False):
            for ex in detail["examples"]:
                st.markdown(f"- **输入**：{ex['input']}")
                if ex["output"]:
                    st.markdown(f"  **输出**：{ex['output']}")
    if detail["resources"]:
        st.markdown("**资源**：" + ", ".join(detail["resources"]))
    if detail["metadata"]:
        with st.expander("查看元数据 · METADATA", expanded=False):
            st.json(detail["metadata"])

    section_label("资产控制")
    _render_actions(sid, score["importance"])


def _render_actions(sid: str, current_importance: int) -> None:
    col1, col2, col3 = st.columns(3)

    # 重要性
    with col1:
        with st.container(border=True):
            st.subheader("重要性")
            st.caption("影响评分与遗忘保护策略")
            value = st.slider(
                "importance", 0, 10, current_importance, key=f"imp_{sid}"
            )
            if st.button("保存重要性", key=f"imp_save_{sid}", use_container_width=True):
                res = svc.set_importance(sid, value)
                (st.success if res["ok"] else st.error)(res["message"])

    # 反馈
    with col2:
        with st.container(border=True):
            st.subheader("运行反馈")
            st.caption("记录信号以驱动后续技能进化")
            feedback_labels = {
                "unknown": "未分类",
                "correction": "纠正",
                "make_aware": "补充认知",
                "rephrase": "重新表述",
                "clarification": "澄清",
            }
            fb = st.selectbox(
                "反馈类型",
                list(feedback_labels),
                format_func=feedback_labels.__getitem__,
                key=f"fb_type_{sid}",
            )
            b1, b2 = st.columns(2)
            if b1.button("成功", key=f"fb_ok_{sid}", use_container_width=True):
                st.success(svc.record_feedback(sid, True, fb)["message"])
            if b2.button("失败", key=f"fb_fail_{sid}", use_container_width=True):
                st.success(svc.record_feedback(sid, False, fb)["message"])

    # 导出
    with col3:
        with st.container(border=True):
            st.subheader("格式交付")
            st.caption("转换并下载到目标 Agent 平台")
            target = st.selectbox("目标格式", svc.list_formats(), key=f"exp_fmt_{sid}")
            result = svc.export_skill(sid, target)
            if result["ok"]:
                ext = {"chatgpt": "json", "cursor": "mdc"}.get(target, "md")
                safe = sid.replace(":", "_").replace("/", "_")
                st.download_button(
                    "下载导出文件",
                    data=result["content"],
                    file_name=f"{safe}.{ext}",
                    mime="text/plain",
                    key=f"dl_{sid}",
                    use_container_width=True,
                )
            else:
                st.error(result["error"])
