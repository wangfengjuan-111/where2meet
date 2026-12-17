"""展示冰箱库存，并通过网页表单追加采购批次。"""
import hashlib
import json
from datetime import date
from html import escape
from uuid import uuid4

import streamlit as st

from .fridge_input import DATA, find_ingredient, save_json
from src.solver.cplex_demo import refresh_inventory

UNIT_LABELS = {"g": "克", "ml": "毫升", "个": "个"}
INVENTORY_PATH = DATA / "fridge_inventory.json"
CATALOG_PATH = DATA / "procurement_ingredients.json"

FRIDGE_STYLE = """
<style>
.fridge-shell-viewport { max-width: 940px; perspective: 1200px; }
.fridge-shell { position: relative; isolation: isolate; overflow: hidden;
  padding: 1.1rem; border-radius: 1.4rem; background: #e8f6f1; color: #173333;
  border: 3px solid #87b9ad; margin-bottom: .8rem; }
.fridge-shelf { display: grid; grid-template-columns: repeat(auto-fit,minmax(130px,1fr));
  gap: .65rem; padding-bottom: .65rem; border-bottom: 4px solid #a3c2ba; margin: 0 0 .65rem; }
.fridge-bin { background: #ffffff; color: #173333; border-radius: .7rem; padding: .65rem .75rem; }
.fridge-bin strong, .fridge-bin span, .fridge-bin small { display: block; }
.fridge-bin span { margin: .2rem 0; }
.fridge-bin small { color: #42625b; }
.fridge-bin small.fridge-soon { color: #93400e; }
.fridge-door { position: absolute; inset: 0; transform-origin: left center;
  background: linear-gradient(110deg,#a7c8bb,#e2ede7); border-radius: 1.1rem;
  pointer-events: none; animation: fridge-open .85s cubic-bezier(.2,.7,.3,1) both; }
.fridge-door::after { content: ""; position: absolute; right: 6%; top: 36%;
  width: .55rem; height: 28%; border-radius: 1rem; background: #517a70; }
@keyframes fridge-open { 0% { transform: rotateY(0); opacity: 1; }
  100% { transform: perspective(900px) rotateY(-105deg); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .fridge-door { display: none; } }
</style>
"""


def format_batch(batch):
    """生成冰箱库存卡片中的用量、到期说明和临期样式。

    Args:
        batch: 已刷新有效期的库存批次。

    Returns:
        用量文本、到期状态文本和临期标记组成的元组。
    """
    unit = batch.get("unit")
    quantity = batch.get("quantity")
    amount = ("充足" if batch.get("is_ample") and quantity is None
              else "数量未填" if quantity is None
              else f"{quantity:g} {UNIT_LABELS.get(unit, unit or '')}")
    days = batch.get("remaining_days")
    if batch.get("is_expired"):
        return amount, "已过期", True
    if batch.get("ignore_expiry"):
        return amount, "不考虑过期", False
    if days is None:
        return amount, "到期日未知", False
    return amount, "今天到期" if days == 0 else f"剩 {days} 天", days <= 2


def show_fridge(batches):
    """渲染带开门动画的冰箱，临期食材优先展示。

    Args:
        batches: 冰箱中的库存批次。
    """
    # 仅展示可用批次，避免把已过期食材误当成可用库存。
    active = sorted((batch for batch in batches if not batch.get("is_expired")),
                    key=lambda batch: (batch.get("remaining_days") is None,
                                       batch.get("remaining_days") or 0, batch["name"]))
    st.subheader("打开冰箱")
    st.caption(f"{len(active)} 个库存批次 · {len(batches) - len(active)} 个已过期")
    # 卡片中的用户输入先转义，再拼接固定的动画样式。
    shelves = []
    for offset in range(0, len(active), 6):
        cards = []
        for batch in active[offset:offset + 6]:
            amount, status, soon = format_batch(batch)
            css_class = ' class="fridge-soon"' if soon else ""
            cards.append(
                f'<div class="fridge-bin"><strong>{escape(batch["name"])}</strong>'
                f'<span>{escape(amount)}</span><small{css_class}>{escape(status)}</small></div>'
            )
        shelves.append('<div class="fridge-shelf">' + "".join(cards) + '</div>')
    contents = "".join(shelves) or "<p>冰箱里还没有可用的库存记录。</p>"
    st.markdown(
        FRIDGE_STYLE + '<div class="fridge-shell-viewport"><div class="fridge-shell">'
        + contents + '<div class="fridge-door" aria-hidden="true"></div></div></div>',
        unsafe_allow_html=True,
    )
    expired = [batch for batch in batches if batch.get("is_expired")]
    if expired:
        with st.expander("查看已过期食材"):
            for batch in expired:
                st.write(f"{batch['name']} · {format_batch(batch)[0]} · {batch['expires_on']} 到期")


def save_batch(name, unit, quantity, expiry, today, quote=None):
    """保存一批新食材，并在需要时补充对应单位的采购报价。

    Args:
        name: 用户选择或填写的食材名称。
        unit: 库存使用的计量单位。
        quantity: 新增库存数量。
        expiry: 到期日期，明确忽略到期时为 None。
        today: 录入日期。
        quote: 新报价的分类、包装量及总价，已有价格时可以省略。

    Raises:
        ValueError: 名称、分量、报价或日期无效。
    """
    if not name or not quantity > 0 or quantity == float("inf"):
        raise ValueError("请填写食材名称和有效的正数数量。")
    if expiry is not None and expiry < today:
        raise ValueError("新购食材的到期日不能早于今天。")
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    ingredient = find_ingredient(catalog, name)
    entry = next((row for row in ingredient["units"] if row["unit"] == unit), None) if ingredient else None
    # 新报价只在目录缺少对应单位价格时写入，不覆盖已有参考值。
    needs_quote = entry is None or entry.get("budget_unit_price_cny") is None
    if needs_quote:
        if quote is None or not 0 < quote["quantity"] < float("inf") or not 0 <= quote["price"] < float("inf"):
            raise ValueError("请填写有效的包装量和总价。")
        if ingredient is None:
            ingredient = {
                "ingredient_id": "ing_" + hashlib.sha256(name.encode()).hexdigest()[:12],
                "name": name, "aliases": [name], "category": quote["category"],
                "subcategory": quote["category"], "original_recipe_units": [], "units": [],
            }
            catalog.append(ingredient)
        excluded = ingredient["category"] == "调味品"
        new_price = {
            "unit": unit, "currency": "CNY",
            "budget_unit_price_cny": 0 if excluded else quote["price"] / quote["quantity"],
            "included_in_recipe_cost": not excluded,
            "budget_exclusion": "seasoning_zero" if excluded else None,
            "price_basis": "user_quote", "price_reference": None,
            "purchase_pack_quantity": quote["quantity"], "purchase_pack_price_cny": quote["price"],
            "source_observations": [{"source": "用户补录", "date": today.isoformat(),
                                     "quantity": quote["quantity"], "unit": unit, "price_cny": quote["price"]}],
        }
        if entry is None:
            ingredient["units"].append(new_price)
        else:
            entry.update(new_price)
    # 保存独立批次，保证同种食材的多个到期日期仍能分开求解。
    batches = json.loads(INVENTORY_PATH.read_text(encoding="utf-8")) if INVENTORY_PATH.exists() else []
    batches.append({
        "batch_id": uuid4().hex, "ingredient_id": ingredient["ingredient_id"],
        "name": ingredient["name"], "entered_name": name, "quantity": quantity, "unit": unit,
        "recorded_on": today.isoformat(), "expires_on": expiry.isoformat() if expiry else None,
        "remaining_days": (expiry - today).days if expiry else None, "ignore_expiry": expiry is None,
        "is_ample": False, "is_expired": False if expiry else None, "expiry_checked_on": today.isoformat(),
    })
    if needs_quote:
        save_json(CATALOG_PATH, catalog)
    save_json(INVENTORY_PATH, batches)


def show_intake(today):
    """显示新购食材的批次录入表单。

    Args:
        today: 当地日期，用于设置默认到期日与写入日期。
    """
    st.subheader("添加新买的食材")
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    by_name = {item["name"]: item for item in catalog}
    choice = st.selectbox("从食材目录选择", list(sorted(by_name)) + ["目录没有这项"],
                          index=None, placeholder="搜索食材名称", key="fridge_catalog_choice")
    if choice is None:
        return
    ingredient = by_name.get(choice)
    name = st.text_input("新食材名称", key="fridge_new_name").strip() if ingredient is None else choice
    if name and ingredient is None:
        try:
            ingredient = find_ingredient(catalog, name)
        except ValueError as exc:
            st.error(str(exc))
            return
    # 单位选择放在表单外，切换后立即决定是否展示报价字段。
    units = list(dict.fromkeys([entry["unit"] for entry in ingredient["units"]] + list(UNIT_LABELS)
                               if ingredient else list(UNIT_LABELS)))
    unit = st.selectbox("库存单位", units, format_func=lambda item: UNIT_LABELS.get(item, item),
                        key="fridge_intake_unit")
    needs_quote = not ingredient or not any(entry["unit"] == unit and entry.get("budget_unit_price_cny") is not None
                                            for entry in ingredient["units"])
    with st.form("new_fridge_batch", clear_on_submit=True):
        quantity = st.number_input("新购数量", min_value=0.01, value=1.0)
        expiry = st.date_input("到期日期", value=today, min_value=today)
        ignore = st.checkbox("这批食材暂不考虑过期")
        quote = None
        if needs_quote:
            st.caption("采购目录还没有这个单位的报价，请补充一次。")
            category = st.text_input("食材大类", placeholder="如：蔬菜") if ingredient is None else ingredient["category"]
            pack = st.number_input("报价对应的数量", min_value=0.01, value=1.0)
            price = st.number_input("这一份的总价（元）", min_value=0.0)
            quote = {"category": category.strip() or "待分类", "quantity": pack, "price": price}
        submitted = st.form_submit_button("加入冰箱", type="primary")
    if submitted:
        try:
            save_batch(name, unit, quantity, None if ignore else expiry, today, quote)
        except (OSError, ValueError) as exc:
            st.error(f"录入失败：{exc}")
        else:
            st.session_state["fridge_message"] = f"已把 {name} 加入冰箱。"
            st.session_state["fridge_added"] = True
            st.session_state.pop("adding_groceries", None)
            st.rerun()


def fridge_step(today):
    """展示库存并让用户选择是否先补录新采购。

    Args:
        today: 用于计算剩余保质期和录入批次的当地日期。
    """
    try:
        batches = refresh_inventory(INVENTORY_PATH, today)
        show_fridge(batches)
        message = st.session_state.pop("fridge_message", None)
        if message:
            st.success(message)
        if st.session_state.get("adding_groceries"):
            show_intake(today)
            label = "完成录入，去规划"
        else:
            added = st.session_state.get("fridge_added")
            st.markdown("**还有其他新买的食材吗？**" if added else "**今天买了新食材吗？**")
            if st.button("继续添加食材" if added else "有，添加新食材", type="primary"):
                st.session_state["adding_groceries"] = True
                st.rerun()
            label = "完成录入，去规划" if added else "没有，跳过去规划"
        if st.button(label):
            st.session_state["planning_started"] = True
            st.session_state.pop("adding_groceries", None)
            st.rerun()
    except (OSError, ValueError) as exc:
        st.error(f"无法读取库存或采购目录：{exc}")
