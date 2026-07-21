"""技能发现、预览与确认纳管页面。"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from skill_manager.gui import services as svc
from skill_manager.gui.ui import inline_note, page_header, process_flow, section_label


_AUTO = "自动识别"


def render() -> None:
    page_header(
        "OPS / 03 · INTAKE",
        "接管 Agent Skills",
        "默认单平台模式：选择一个平台目录，后续操作直接作用于该目录，并在修改前创建同级备份。",
        status="安全预览模式",
        tone="success",
    )
    process_flow(
        [
            "发现来源",
            "检查解析与冲突",
            "确认接管目录",
        ]
    )
    inline_note("扫描仅做只读预览；接管目录本身不改文件。首次合并、优化或遗忘前才会创建同级备份并事务写回。")

    initial = st.session_state.pop("import_initial_tab", "auto")
    if initial == "folder":
        tab_folder, tab_scan, tab_file = st.tabs(["01 选择文件夹", "02 自动扫描", "03 上传文件"])
    else:
        tab_scan, tab_folder, tab_file = st.tabs(["01 自动扫描", "02 选择文件夹", "03 上传文件"])
    with tab_scan:
        _render_auto_scan()
    with tab_folder:
        _render_folder()
    with tab_file:
        _render_files()


def _platform_select(key: str) -> str | None:
    options = [_AUTO] + svc.list_formats()
    value = st.selectbox("来源平台", options, key=key)
    return None if value == _AUTO else value


def _render_auto_scan() -> None:
    with st.container(border=True):
        st.subheader("发现标准位置")
        st.caption("STANDARD LOCATION DISCOVERY")
        st.write("检查当前用户与项目的 Codex、Claude、Qoder、Cursor 和 Copilot 标准目录，不搜索整块磁盘。")
        if st.button(
            "开始自动扫描",
            type="primary",
            key="scan_standard",
            use_container_width=True,
        ):
            st.session_state["preview_auto"] = svc.discover_standard_skills()
    _render_preview("preview_auto", "auto")


def _render_folder() -> None:
    with st.container(border=True):
        st.subheader("接管一个平台目录")
        st.caption("DIRECTORY INTAKE")
        platform = _platform_select("folder_platform")
        path = st.text_input("目录路径", key="folder_local_path").strip()
        recursive = st.checkbox("递归子目录", value=True, key="folder_recursive")
        st.caption("请输入 Agent 实际使用的 skills/rules 目录；程序不会复制到 data/skills。")
        if st.button(
            "只读预览目录",
            type="primary",
            disabled=not path,
            key="preview_local_folder",
            use_container_width=True,
        ):
            st.session_state["preview_folder"] = svc.preview_directory(
                path, recursive=recursive, platform=platform
            )
    _render_preview("preview_folder", "folder")


def _render_files() -> None:
    with st.container(border=True):
        st.subheader("上传一个或多个技能文件")
        st.caption("FILE INTAKE · MD / MDC / JSON")
        if not svc.overview_stats().get("managed_root"):
            st.info("请先接管一个 Agent 平台目录；上传文件将写入该平台目录。")
            return
        platform = _platform_select("file_platform")
        uploaded = st.file_uploader(
            "选择文件", type=["md", "mdc", "json"], accept_multiple_files=True,
            key="file_uploader",
        )
        if uploaded and st.button(
            "预览文件",
            type="primary",
            key="preview_files",
            use_container_width=True,
        ):
            st.session_state["preview_files_data"] = svc.preview_uploaded(
                [(item.name, item.getvalue()) for item in uploaded], platform
            )
    _render_preview("preview_files_data", "files")


def _render_preview(state_key: str, widget_key: str) -> None:
    candidates: list[dict[str, Any]] = st.session_state.get(state_key, [])
    if not candidates:
        return

    roots = sorted({
        (row.get("platform", ""), row.get("managed_root", ""))
        for row in candidates if row.get("managed_root")
    })
    if len(roots) > 1:
        labels = [f"{platform} · {path}" for platform, path in roots]
        selected_label = st.selectbox(
            "选择本次要接管的平台目录",
            labels,
            key=f"{widget_key}_managed_root",
        )
        selected = roots[labels.index(selected_label)]
        candidates = [
            row for row in candidates
            if (row.get("platform", ""), row.get("managed_root", "")) == selected
        ]

    section_label(f"扫描预览 · {len(candidates)} 项")
    status_counts = {
        name: sum(row.get("status") == name for row in candidates)
        for name in ("新增", "可更新", "冲突", "已管理")
    }
    metrics = st.columns(4)
    metrics[0].metric("新增", status_counts["新增"])
    metrics[1].metric("可更新", status_counts["可更新"])
    metrics[2].metric("冲突", status_counts["冲突"])
    metrics[3].metric("已管理", status_counts["已管理"])
    display = [{
        "平台": row.get("platform", ""),
        "作用域": row.get("scope", ""),
        "技能 ID": row.get("skill_id", ""),
        "状态": row.get("status", ""),
        "路径": row.get("path", ""),
        "解析信息": row.get("error", ""),
    } for row in candidates]
    st.dataframe(
        pd.DataFrame(display),
        use_container_width=True,
        hide_index=True,
        height=min(420, 44 + len(display) * 35),
    )

    local_folder = any(row.get("managed_root") for row in candidates)
    conflicts = [row for row in candidates if row.get("status") == "冲突"]
    choices: dict[str, str] = {}
    if conflicts and not local_folder:
        st.warning("检测到同 ID 不同内容。默认跳过；只有你明确选择后才会写入当前平台。")
        with st.container(border=True):
            st.caption("CONFLICT RESOLUTION")
            for index, row in enumerate(conflicts):
                label = f"{row['skill_id']} · {row['path']}"
                choice = st.selectbox(
                    label, ["跳过", "用此版本覆盖"], key=f"{widget_key}_conflict_{index}"
                )
                choices[row["path"]] = "replace" if choice == "用此版本覆盖" else "skip"

    actionable = (
        any(row.get("_skill") is not None for row in candidates)
        if local_folder
        else any(row.get("status") in {"新增", "可更新", "冲突"} for row in candidates)
    )
    if st.button(
        "确认接管目录" if local_folder else "写入当前平台",
        type="primary", disabled=not actionable,
        key=f"{widget_key}_confirm",
        use_container_width=True,
    ):
        result = svc.import_previewed(candidates, choices)
        st.session_state.pop(state_key, None)
        if result["ok"] and result.get("managed_root"):
            st.success(
                f"已接管：{result['managed_root']}；修改前备份到：{result['backup_root']}"
            )
        elif result["ok"]:
            st.success(
                f"完成：新增 {result['added']}，更新 {result['updated']}，"
                f"跳过 {result['skipped']}，冲突 {result['conflicts']}，失败 {result['failed']}。"
            )
        else:
            st.error("操作未完成，原目录未被修改。")
        for item in result["details"]:
            if item["result"] == "失败":
                st.error(f"{item['path']}: {item['error']}")
