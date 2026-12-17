"""提供菜单表单、菜谱做法、营养分析和采购清单页面。"""
import csv
import io
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from src.input.constraints_input import build_plan, child_ages
from src.input.fridge_page import fridge_step
from src.solver.cplex_demo import MEAL_NAMES, ROLE_NAMES, solve_plan

NUTRIENTS = [
    ("kcal", "热量", "千卡"), ("protein", "蛋白质", "克"),
    ("carbs", "碳水", "克"), ("fat", "脂肪", "克"),
]
UNIT_NAMES = {"g": "克", "ml": "毫升"}


def csv_bytes(rows):
    """编码可供用户下载的采购清单。

    Args:
        rows: 字段统一且非空的采购记录。

    Returns:
        带 UTF-8 BOM 的 CSV 字节。
    """
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def show_menu(menu, people):
    """按查询日期展示菜单及每道菜的用量和做法。

    Args:
        menu: 求解器返回的菜单条目。
        people: 计划用餐人数。
    """
    days = list(dict.fromkeys(item["date"] for item in menu))
    day = st.selectbox("查看日期", days)
    # 只显示当前日期已安排的餐次，食材用量随实际制作份量缩放。
    for meal, label in MEAL_NAMES.items():
        dishes = [item for item in menu if item["date"] == day and item["meal"] == meal]
        if not dishes:
            continue
        st.subheader(label)
        for item in dishes:
            recipe = item["recipe"]
            portion = item["portion_per_person"]
            emoji = recipe.get("emoji") or ""
            with st.expander(f"{emoji} {recipe['name']} · {ROLE_NAMES[item['role']]}"):
                st.caption(f"全家合计 {portion * people:.2f} 菜谱份 · 人均 {portion:.2f} 菜谱份")
                st.markdown("**食材用量**")
                st.dataframe([
                    {"食材": ingredient["name"],
                     "用量": round(ingredient["quantity"] * portion * people, 2),
                     "单位": UNIT_NAMES.get(ingredient["unit"], ingredient["unit"])}
                    for ingredient in recipe["ingredients"]
                ], hide_index=True, width="stretch")
                st.markdown("**做法**")
                for index, step in enumerate(recipe["steps"], start=1):
                    st.write(f"{index}. {step}")


def show_nutrition(menu, groups):
    """分析当前求解菜单中每道菜和当天的实际营养。

    Args:
        menu: 求解器返回的菜单条目。
        groups: 用餐人群及各组的份量比例和营养目标。
    """
    st.subheader("当前菜单的营养分析")
    filters = st.columns(2)
    dates = list(dict.fromkeys(item["date"] for item in menu))
    day = filters[0].selectbox("营养分析日期", dates, key="nutrition_date")
    labels = ["成人" if group["group"] == "adult" else f"{group['age']} 岁儿童" for group in groups]
    group_index = filters[1].selectbox("每人用量", range(len(groups)), format_func=labels.__getitem__)
    group = groups[group_index]

    # 按菜谱份量和人群分餐系数计算逐菜营养，最后再对显示值取整。
    totals = defaultdict(float)
    dishes = []
    for item in menu:
        if item["date"] != day:
            continue
        recipe = item["recipe"]
        portion = item["portion_per_person"] * group["portion_scale"]
        row = {"餐次": MEAL_NAMES[item["meal"]], "菜品": recipe["name"], "菜谱份": round(portion, 2)}
        for key, label, unit in NUTRIENTS:
            amount = recipe["kcal"] if key == "kcal" else recipe["nutrition"][key]
            actual = amount * portion
            totals[key] += actual
            row[f"{label}（{unit}）"] = round(actual, 1)
        dishes.append(row)
    st.markdown("**每道菜贡献**")
    st.dataframe(dishes, hide_index=True, width="stretch")

    # 将同日各菜的实际估算合计，与所选人群的目标区间比较。
    comparison = []
    for key, label, unit in NUTRIENTS:
        metric = key if key == "kcal" else f"{key}_g"
        lower = group["targets"][f"min_daily_{metric}_per_person"]
        upper = group["targets"][f"max_daily_{metric}_per_person"]
        value = totals[key]
        if value < lower - 1e-5:
            status = "低于参考范围"
        elif value > upper + 1e-5:
            status = "高于参考范围"
        else:
            status = "范围内"
        comparison.append({"指标": f"{label}（{unit}）", "当前菜单合计": round(value, 1),
                           "参考范围": f"{lower:g}–{upper:g}", "结果": status})
    st.markdown("**当日所选餐次合计**")
    st.dataframe(comparison, hide_index=True, width="stretch")
    st.caption("按当前菜单的实际分配份量估算，数值为所选人群每人用量。")


def show_purchases(purchases):
    """按购买日期展示采购明细并提供 CSV 下载。

    Args:
        purchases: 扣除有效库存后的计价采购条目。
    """
    if not purchases:
        st.success("这份菜单无需新增计价采购。")
        return
    # 按采购日期排列实际缺口，复用同一份数据生成表格和下载文件。
    rows = [{
        "日期": item["date"], "食材": item["ingredient"], "采购量": round(item["quantity"], 2),
        "单位": UNIT_NAMES.get(item["unit"], item["unit"]),
        "包装数": item["packages"], "估算金额（元）": round(item["cost_cny"], 4),
    } for item in sorted(purchases, key=lambda item: (item["date"], item["ingredient"]))]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.download_button("下载采购清单 CSV", csv_bytes(rows), "采购清单.csv", "text/csv")
    st.caption("清单已扣除可用冰箱库存。普通水和调味品按现有成本口径不列入计价采购。")


def main():
    """渲染表单并显示当前会话最近一次求解结果。"""
    st.set_page_config(page_title="冰箱菜单计划", page_icon="🍽️", layout="wide")
    st.title("冰箱菜单计划")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    # 先查看库存并选择是否补录，确认后才进入规划表单。
    if not st.session_state.get("planning_started"):
        fridge_step(today)
        return
    if st.button("返回冰箱"):
        st.session_state.pop("planning_started", None)
        st.session_state.pop("plan_result", None)
        st.rerun()
    st.write("安排每天吃什么、怎么做，以及还需要买什么。")
    # 只在提交表单时读取输入并调用求解器，切换结果页面不会重新求解。
    with st.form("planning"):
        st.subheader("设置用餐计划")
        first, second, third = st.columns(3)
        start = first.date_input("开始日期", today)
        days = second.number_input("规划天数", min_value=1, value=2, step=1)
        adults = third.number_input("成人数", min_value=0, value=1, step=1)
        children = st.text_input("儿童年龄（可选）", placeholder="例如：6, 10")
        meals = st.multiselect("每天安排的餐次", list(MEAL_NAMES), default=list(MEAL_NAMES),
                              format_func=MEAL_NAMES.__getitem__)
        budget = st.text_input("采购预算（元，可选）", placeholder="留空表示不限")
        st.caption("早餐一主食一菜，午餐和晚餐各一主食一荤一素。")
        submitted = st.form_submit_button("生成菜单", type="primary")
    # 先清除旧结果，确保校验失败或无解时不会显示过期方案。
    if submitted:
        st.session_state.pop("plan_result", None)
        try:
            ages = child_ages(children.strip()) if children.strip() else []
            if not meals:
                raise ValueError("请至少选择一个餐次。")
            try:
                amount = float(budget.strip()) if budget.strip() else None
            except ValueError:
                raise ValueError("采购预算请输入非负金额。") from None
            if amount is not None and not 0 <= amount < float("inf"):
                raise ValueError("采购预算请输入非负金额。")
            required = {
                "planning_days": days, "people": adults + len(ages),
                "meal_types": [meal for meal in MEAL_NAMES if meal in meals],
                "total_budget_cny": amount,
            }
            config = build_plan(adults, ages, required)
            with st.spinner("正在搭配菜单并计算采购量…"):
                result = solve_plan(config, start)
            st.session_state["plan_result"] = (config, result)
        except (OSError, ValueError, RuntimeError) as exc:
            st.error(f"这次没能生成菜单：{exc}")
    # 从当前会话恢复结果，分开呈现菜单、营养和采购。
    if "plan_result" not in st.session_state:
        return
    config, result = st.session_state["plan_result"]
    required = config["required"]
    estimate, horizon, servings = st.columns(3)
    estimate.metric("新增采购预算", f"¥{result['purchase_cost']:.2f}")
    horizon.metric("规划天数", f"{required['planning_days']} 天")
    servings.metric("用餐人数", f"{required['people']} 人")
    menu_tab, nutrition_tab, purchase_tab = st.tabs(["菜单与做法", "营养分析", "采购清单"])
    with menu_tab:
        show_menu(result["menu"], required["people"])
    with nutrition_tab:
        show_nutrition(result["menu"], config["nutrition_groups"])
    with purchase_tab:
        show_purchases(result["purchases"])


if __name__ == "__main__":
    main()
