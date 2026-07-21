"""Streamlit 入口 — Skill Manager 图形界面.

启动方式（项目根目录）：
    skill-manager gui
    # 或
    python -m streamlit run src/skill_manager/gui/app.py
"""

from __future__ import annotations

import streamlit as st


@st.dialog("解除目录接管")
def _clear_library_dialog() -> None:
    from skill_manager.gui import services as svc

    count = svc.overview_stats()["total"]
    st.warning(f"将停止管理当前目录中的 {count} 个技能，并清理对应相似度缓存和待优化项。")
    st.write("Agent 平台中的技能文件、同级备份、使用日志、版本历史和审计记录都不会被删除。")
    confirmed = st.checkbox("我确认解除当前平台目录的接管")
    if st.button("确认解除", type="primary", disabled=not confirmed, use_container_width=True):
        result = svc.clear_managed_skills()
        st.session_state["clear_result"] = result
        st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Skill Manager · Agent Operations",
        page_icon=":material/hub:",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    from skill_manager.gui import services as svc
    from skill_manager.gui.pages import (
        import_page,
        optimize_forget,
        overview,
        similarity,
        skills,
    )
    from skill_manager.gui.ui import apply_theme, sidebar_brand

    apply_theme()

    overview_page = st.Page(
        overview.render,
        title="总览",
        icon=":material/space_dashboard:",
        default=True,
    )
    import_page_def = st.Page(
        import_page.render,
        title="添加技能",
        icon=":material/add_circle:",
        url_path="import",
    )
    st.session_state["import_page"] = import_page_def
    nav = st.navigation(
        [
            overview_page,
            st.Page(
                skills.render,
                title="技能库",
                icon=":material/inventory_2:",
                url_path="skills",
            ),
            import_page_def,
            st.Page(
                similarity.render,
                title="相似度与合并",
                icon=":material/hub:",
                url_path="similarity",
            ),
            st.Page(
                optimize_forget.render,
                title="优化与遗忘",
                icon=":material/auto_fix_high:",
                url_path="optimize-forget",
            ),
        ]
    )

    with st.sidebar:
        stats = svc.overview_stats()
        health = svc.daemon_health()
        sidebar_brand(stats["total"], bool(health.get("is_running")))
        if stats.get("managed_root"):
            st.caption(
                f"当前平台：{stats['managed_platform']}\n\n"
                f"目录：{stats['managed_root']}"
            )
        else:
            st.caption("当前未接管平台目录")
        st.caption("系统控制")
        if st.button("↻  从磁盘刷新", use_container_width=True):
            svc.reload_registry()
            st.rerun()

        count = stats["total"]
        if st.button(
            "解除目录接管",
            disabled=not bool(stats.get("managed_root")),
            use_container_width=True,
            help="停止管理当前平台目录，不删除其中任何技能",
        ):
            _clear_library_dialog()
        clear_result = st.session_state.pop("clear_result", None)
        if clear_result:
            st.success(
                f"已解除 {clear_result.get('detached', 0)} 个技能的接管，清理 "
                f"{clear_result['cache_cleared']} 条缓存，移出 "
                f"{clear_result['dequeued']} 个待办。"
            )
            for failure in clear_result["failures"]:
                st.error(failure)
        st.caption("LOCAL WORKSPACE · ./data")

    nav.run()


if __name__ == "__main__":
    main()
