import streamlit as st


def show_plan(rows, *, live=False):
    count = sum(row["status"]=="已完成" for row in rows)
    failed = sum(row["status"]=="失败" for row in rows)
    title = f"贷后风险分析 · {count}/{len(rows)} 已完成"
    if failed:
        title += f" · {failed} 项失败"
    with st.container(width=360, gap="xxsmall"):
        with st.expander(title, expanded=live or bool(failed)):
            for row in rows:
                st.text(f"{row['status']}  ·  {row['title']}")
                if row.get("reason"):
                    st.text(row["reason"])
