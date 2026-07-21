"""总览看板页面."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from skill_manager.gui import services as svc
from skill_manager.gui.ui import empty_state, page_header, section_label


def render() -> None:
    stats = svc.overview_stats()
    health = svc.daemon_health()

    running = bool(health.get("is_running"))
    page_header(
        "OPS / 01 · OVERVIEW",
        "技能运维总览",
        "观察技能资产、自动化作业与评分信号，快速定位当前最值得处理的工作。",
        status="守护进程在线" if running else "守护进程待机",
        tone="success" if running else "neutral",
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("技能资产", stats["total"], help="当前纳入管理的技能副本")
    c2.metric("来源格式", len(stats["formats"]), help="当前注册的技能格式数量")
    c3.metric("运行状态", "在线" if running else "待机")
    c4.metric("进化队列", health.get("evolution_queue_size", 0), help="等待优化的技能数量")

    if stats["total"] == 0:
        empty_state(
            "NO ASSETS DETECTED",
            "技能库尚未建立",
            "从常用 Agent 的标准目录发现技能，或选择一个文件夹开始。扫描阶段只生成预览，不会写入管理库。",
        )
        empty_left, empty_right, _ = st.columns([1, 1, 2])
        if empty_left.button("开始自动扫描", type="primary", use_container_width=True):
            st.session_state["import_initial_tab"] = "auto"
            st.switch_page(st.session_state["import_page"])
        if empty_right.button("选择技能文件夹", use_container_width=True):
            st.session_state["import_initial_tab"] = "folder"
            st.switch_page(st.session_state["import_page"])

    section_label("资产分布与自动化状态")
    left, right = st.columns([1, 1])

    with left:
        with st.container(border=True):
            st.subheader("按格式分布")
            st.caption("FORMAT DISTRIBUTION")
            by_format = stats["by_format"]
            if by_format:
                df = pd.DataFrame(
                    {"格式": list(by_format.keys()), "数量": list(by_format.values())}
                )
                st.bar_chart(
                    df,
                    x="格式",
                    y="数量",
                    color="#f0b44d",
                    height=300,
                )
            else:
                st.info("暂无技能。确认扫描结果后，资产分布将在此出现。")

    with right:
        with st.container(border=True):
            st.subheader("守护进程遥测")
            st.caption("DAEMON TELEMETRY")
            telemetry = pd.DataFrame(
                {
                    "作业": ["相似度扫描", "技能优化", "遗忘扫描", "AB fail-open"],
                    "最近信号": [
                        str(health.get("last_similarity_at", "尚未执行")),
                        str(health.get("last_optimize_at", "尚未执行")),
                        str(health.get("last_forget_at", "尚未执行")),
                        str(health.get("ab_gate_fail_open_count", 0)),
                    ],
                }
            )
            st.dataframe(telemetry, use_container_width=True, hide_index=True, height=178)
            bc1, bc2 = st.columns(2)
            if bc1.button("触发相似度扫描", use_container_width=True):
                svc.trigger_similarity_scan()
                st.success("已写入触发信号（守护进程运行时生效）")
            if bc2.button("触发技能优化", use_container_width=True):
                svc.trigger_optimize()
                st.success("已写入触发信号（守护进程运行时生效）")

    section_label("评分领先资产")
    rows = svc.ranking(limit=10)
    if rows:
        rank_left, rank_right = st.columns([1.35, 1])
        with rank_left:
            st.dataframe(
                pd.DataFrame(rows),
                use_container_width=True,
                hide_index=True,
                height=385,
                column_config={
                    "总分": st.column_config.ProgressColumn(
                        "总分", min_value=0, max_value=100, format="%.1f"
                    ),
                },
            )
        with rank_right:
            chart_df = pd.DataFrame(rows)[["名称", "总分"]]
            st.bar_chart(
                chart_df,
                x="名称",
                y="总分",
                color="#69c7d0",
                horizontal=True,
                height=385,
            )
    else:
        st.info("暂无评分数据。")

    section_label("运行日志")
    with st.expander("查看守护进程末尾 30 行", expanded=False):
        st.code(svc.tail_log(lines=30), language="log")
