"""使用 CPLEX 生成菜单、食材采购和批次库存方案。"""
import argparse
import json
import re
from tempfile import NamedTemporaryFile
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import cplex

if __package__:
    from .batch_inventory import build_inventory
else:
    from batch_inventory import build_inventory

ROOT = Path(__file__).resolve().parents[2]
CANDIDATES_PER_MEAL = 6
MEAL_NAMES = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}


def daily_ingredient_needs(recipe, people):
    """汇总指定人数制作一份标准菜谱的食材需求。

    Args:
        recipe: 带标准用量的菜谱。
        people: 用餐人数。

    Returns:
        按食材 ID 和单位索引的需求量。
    """
    needs = defaultdict(float)
    for item in recipe["ingredients"]:
        needs[item["ingredient_id"], item["unit"]] += item["quantity"] * people
    return dict(needs)


def refresh_inventory(path, today):
    """刷新并持久化库存批次有效期状态。

    Args:
        path: 库存 JSON 路径。
        today: 当地检查日期。

    Returns:
        刷新后的批次记录列表。
    """
    if not path.exists():
        return []
    batches = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    # 按当地日期刷新显示状态；到期当天剩余零天但仍可用。
    for batch in batches:
        expiry = batch.get("expires_on")
        days_left = ((date.fromisoformat(expiry) - today).days
                     if expiry and not batch.get("ignore_expiry") else None)
        fields = {
            "remaining_days": max(0, days_left) if days_left is not None else None,
            "is_expired": days_left < 0 if days_left is not None else None,
            "expiry_checked_on": today.isoformat(),
        }
        if any(batch.get(key) != value for key, value in fields.items()):
            batch.update(fields)
            changed = True
    # 仅在内容变化时写回库存，原子替换以保留完整文件。
    if changed:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            try:
                json.dump(batches, file, ensure_ascii=False, indent=2, allow_nan=False)
                file.write("\n")
                file.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    return batches


def load_inventory(batches, start, catalog):
    """按计划起始日建立可用于求解的库存批次。

    Args:
        batches: 原始库存记录。
        start: 计划起始日期。
        catalog: 以食材 ID 为键的食材目录。

    Returns:
        有限批次库存和充足库存有效日的元组。
    """
    stock, ample = defaultdict(list), defaultdict(int)
    # 排除尚未入库及已过期批次，并记录相对于计划开始的最后可用日。
    for batch in batches:
        if batch.get("recorded_on") and date.fromisoformat(batch["recorded_on"]) > start:
            continue
        expiry = batch.get("expires_on")
        last_day = float("inf") if batch.get("ignore_expiry") else (
            (date.fromisoformat(expiry) - start).days + 1 if expiry else 0
        )
        if last_day < 1:
            continue
        ingredient = batch["ingredient_id"]
        if batch.get("is_ample"):
            ample[ingredient] = max(ample[ingredient], last_day)
            continue
        unit, quantity = batch["unit"], batch["quantity"]
        # 鸡蛋按每个约 55 克换算，与菜谱用量口径一致。
        if catalog[ingredient]["name"] == "鸡蛋" and unit == "个":
            unit, quantity = "g", quantity * 55
        stock[ingredient, unit].append((last_day, quantity))
    return {key: sorted(batches) for key, batches in stock.items()}, dict(ample)


DAILY_RULES = {
    "min_daily_kcal_per_person": ("kcal", "G"),
    "max_daily_kcal_per_person": ("kcal", "L"),
    "min_daily_protein_g_per_person": ("protein", "G"),
    "max_daily_protein_g_per_person": ("protein", "L"),
    "max_daily_fat_g_per_person": ("fat", "L"),
    "min_daily_fat_g_per_person": ("fat", "G"),
    "max_daily_carbs_g_per_person": ("carbs", "L"),
    "min_daily_carbs_g_per_person": ("carbs", "G"),
}
ROLE_NAMES = {"staple": "主食", "dish": "菜", "soup": "汤", "meat_dish": "荤菜", "vegetable_dish": "素菜", "mixed_dish": "荤素配菜"}


def recipe_role(recipe, catalog):
    """确定菜谱属于主食、菜品还是汤。

    Args:
        recipe: 待分类菜谱。
        catalog: 以食材 ID 为键的食材目录。

    Returns:
        求解器使用的菜品类别代码。
    """
    if recipe.get("recipe_role") in ROLE_NAMES:
        return recipe["recipe_role"]
    name = recipe["name"]
    if re.search(r'粥|炒米|泡饭|米线|米粉|饭团|粢饭糕|糖糕|(?:饭|面|饼|包|馒头|馍|饺|馄饨|烧卖|年糕|锅盔)$', name):
        return "staple"
    if re.search(r'汤|羹|煲汤', name) and not re.search(r'蛋羹|蒸.*羹|汤圆|汤包|汤面', name):
        return "soup"
    # 按固体食材中肉及水产的比例分类，少量肉配料也不算素菜。
    solids = [item for item in recipe["ingredients"] if item["unit"] == "g"
              and catalog[item["ingredient_id"]]["category"] != "调味品"]
    meat = sum(item["quantity"] for item in solids
               if catalog[item["ingredient_id"]]["category"] in {"肉类", "水产"})
    if meat == 0:
        return "vegetable_dish"
    if meat >= 0.20 * sum(item["quantity"] for item in solids):
        return "meat_dish"
    return "mixed_dish"


def main():
    """从命令行读取规划文件并打印求解结果。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat, help="计划首日 YYYY-MM-DD")
    parser.add_argument("--constraints", type=Path,
                        default=ROOT / "src" / "model_data" / "planning_constraints.json")
    parser.add_argument("--candidates-per-meal", type=int)
    args = parser.parse_args()
    if args.candidates_per_meal is not None and args.candidates_per_meal < 1:
        parser.error("--candidates-per-meal 必须为正整数")
    config = json.loads(args.constraints.read_text(encoding="utf-8"))
    result = solve_plan(config, args.start_date, args.candidates_per_meal)
    print_result(result)


def solve_plan(config, start=None, candidate_limit=None):
    """构造并求解指定候选集内的菜单规划模型。

    Args:
        config: 菜单规划和可选目标配置。
        start: 计划起始日期，默认用上海当地当天。
        candidate_limit: 每个餐次和菜品类别的候选上限。

    Returns:
        包含菜单、采购量、成本分项和求解状态的字典。

    Raises:
        ValueError: 求解参数或食材规格无效。
        RuntimeError: 模型超出社区版规模或未得到最优解。
    """
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    start = start or today
    # 求解前刷新库存，再读取食谱和采购数据，按食材单位建立报价索引。
    batches = refresh_inventory(ROOT / "data" / "fridge_inventory.json", today)
    recipes = json.loads((ROOT / "data" / "recipes.json").read_text(encoding="utf-8"))
    catalog = {
        item["ingredient_id"]: item for item in json.loads(
            (ROOT / "data" / "procurement_ingredients.json").read_text(encoding="utf-8")
        )
    }
    entries = {
        (ingredient_id, entry["unit"]): entry
        for ingredient_id, item in catalog.items() for entry in item["units"]
    }
    settings = config["required"]
    # 把采购与库存费用分项计价，检查排除规则和容量参数是否有效。
    weights = {"waste": 1.0, "risk": 0.25, "nutrition": 0.0, "preference": 0.0}
    weights.update(config.get("objective_weights", {}))
    if any(not 0 <= value < float("inf") for value in weights.values()):
        raise ValueError("目标函数权重须为有限非负数")
    exclusions = set(config.get("excluded_ingredient_ids", []))
    if exclusions - catalog.keys():
        raise ValueError("排除的食材 ID 不在采购表中")
    capacity = config.get("inventory", {}).get("capacity")
    if capacity is not None and not 0 <= capacity < float("inf"):
        raise ValueError("库存容量须为有限非负数")
    nutrition_normalizers = config.get("nutrition_normalizers", {})
    preference_scores = config.get("recipe_preference_scores", {})
    recipes = [r for r in recipes
               if not any(i["ingredient_id"] in exclusions and i["quantity"] > 0 for i in r["ingredients"])]

    people, days = settings["people"], settings["planning_days"]
    budget = settings["total_budget_cny"]
    stock, ample = load_inventory(batches, start, catalog)
    if capacity is not None and ample:
        raise ValueError("启用库存容量前，请将标记为充足的库存录入实际数量")
    if config.get("schema_version") != 2:
        raise ValueError("请先用新版约束录入脚本生成规划参数")
    composition = config["meal_composition"]
    nutrition_targets = config.get("nutrition_targets", {})
    nutrition_groups = config.get("nutrition_groups") or [
        {"portion_scale": 1, "targets": nutrition_targets}
    ]
    candidate_limit = candidate_limit or (10 if nutrition_targets else CANDIDATES_PER_MEAL)
    diversity = config["diversity"]
    roles = {recipe["id"]: recipe_role(recipe, catalog) for recipe in recipes}
    # 没有对应餐次标签的菜谱不进入该餐次的候选池。
    recipes_by_meal = defaultdict(list)
    for recipe in recipes:
        for meal in set(recipe.get("mealType", [])):
            recipes_by_meal[meal].append(recipe)
    pools = {}
    # 在餐次与品类内缩小候选池；需要达到营养目标时兼顾高蛋白菜品。
    for meal in settings["meal_types"]:
        counts = composition[meal]
        if counts.get("dish", 0) and (counts.get("meat_dish", 0) or counts.get("vegetable_dish", 0)):
            raise ValueError(f"{meal} 请在菜品总数和分别指定荤素之间选择一种")
        for role, required_count in counts.items():
            if required_count == 0:
                continue
            eligible = sorted(
                (r for r in recipes_by_meal[meal] if roles[r["id"]] == role or role == "dish" and roles[r["id"]] in {"meat_dish", "vegetable_dish", "mixed_dish"}),
                key=lambda r: (r["recipe_cost_cny"], r["id"]),
            )
            count = min(candidate_limit, len(eligible))
            if count < required_count:
                raise ValueError(f"{MEAL_NAMES[meal]}的{ROLE_NAMES[role]}候选不足")
            if nutrition_targets:
                anchor_count = (count + 1) // 2
                cheapest = eligible[:anchor_count]
                chosen = {recipe["id"] for recipe in cheapest}
                protein_rich = sorted(
                    (r for r in eligible if r["id"] not in chosen),
                    key=lambda r: (-r["nutrition"]["protein"], r["recipe_cost_cny"], r["id"]),
                )
                pools[meal, role] = cheapest + protein_rich[:count - anchor_count]
            else:
                pools[meal, role] = eligible[:count]

    choices, slot_indices = [], []
    by_recipe, by_recipe_day = defaultdict(list), defaultdict(list)
    # 把候选菜品复制到每天并建立餐型和重复次数所需的索引。
    for day in range(1, days + 1):
        for (meal, role), pool in pools.items():
            indices = []
            for recipe in pool:
                index = len(choices)
                indices.append(index)
                if role != "staple":
                    by_recipe[recipe["id"]].append(index)
                    by_recipe_day[recipe["id"], day].append(index)
                choices.append((day, meal, recipe, daily_ingredient_needs(recipe, people)))
            slot_indices.append((indices, composition[meal][role], meal, role))

    with cplex.Cplex() as model:
        model.set_results_stream(None)
        model.set_log_stream(None)
        model.objective.set_sense(model.objective.sense.minimize)
        model.variables.add(types=[model.variables.type.binary] * len(choices))
        # 将是否选菜的二元变量与连续份量绑定，未选中的菜份量为零。
        portion_indices = list(range(len(choices), 2 * len(choices)))
        model.variables.add(lb=[0.0] * len(choices), ub=[1.0] * len(choices))
        min_portion = 0.15 if nutrition_targets else 1.0
        for selected, portion in enumerate(portion_indices):
            model.linear_constraints.add(
                lin_expr=[
                    cplex.SparsePair(ind=[selected, portion], val=[-1.0, 1.0]),
                    cplex.SparsePair(ind=[selected, portion], val=[-min_portion, 1.0]),
                ],
                senses=["L", "G"], rhs=[0.0, 0.0],
            )

        # 约束每餐各类菜品的数量，以及用户提供的制作份量范围。
        for indices, count, meal, role in slot_indices:
            model.linear_constraints.add(
                lin_expr=[cplex.SparsePair(ind=indices, val=[1.0] * len(indices))],
                senses=["E"], rhs=[float(count)],
            )
            bounds = config.get("meal_portion_bounds", {}).get(meal, {}).get(role, {})
            lower, upper = bounds.get("min", count * min_portion), bounds.get("max", count)
            if not 0 <= lower <= upper:
                raise ValueError(f"{meal}/{role} 制作量上下限无效")
            if lower > count * min_portion or upper < count:
                model.linear_constraints.add(
                    lin_expr=[cplex.SparsePair(ind=[portion_indices[i] for i in indices],
                                               val=[1.0] * len(indices))] * 2,
                    senses=["G", "L"], rhs=[float(lower), float(upper)],
                )

        # 按日及按整个周期限制非主食重复出现的次数。
        for groups, maximum in (
            (by_recipe_day, diversity["max_non_staple_per_day"]),
            (by_recipe, diversity["max_non_staple_per_plan"]),
        ):
            for indices in groups.values():
                if len(indices) > maximum:
                    model.linear_constraints.add(
                        lin_expr=[cplex.SparsePair(ind=indices, val=[1.0] * len(indices))],
                        senses=["L"], rhs=[float(maximum)],
                    )
        deviations = {}
        # 按人群份量系数约束每日营养，启用软约束时为偏差计分。
        for group in nutrition_groups:
            for kind, bound in group["targets"].items():
                metric, sense = DAILY_RULES[kind]
                for day in range(1, days + 1):
                    indices = [i for i, choice in enumerate(choices) if choice[0] == day]
                    values = [float(choices[i][2]["kcal"] if metric == "kcal"
                                    else choices[i][2]["nutrition"][metric]) for i in indices]
                    terms = {portion_indices[i]: value * group["portion_scale"]
                             for i, value in zip(indices, values)}
                    if weights["nutrition"]:
                        deviation = model.variables.get_num()
                        model.variables.add(lb=[0.0])
                        terms[deviation] = 1.0 if sense == "G" else -1.0
                        normalizer = nutrition_normalizers.get(metric, max(abs(bound), 1.0))
                        if not 0 < normalizer < float("inf"):
                            raise ValueError(f"{metric} 营养偏差归一化系数须为有限正数")
                        deviations[deviation] = 1 / normalizer
                    model.linear_constraints.add(
                        lin_expr=[cplex.SparsePair(ind=list(terms), val=list(terms.values()))],
                        senses=[sense], rhs=[float(bound)],
                    )
        # 把菜单份量转换成每日食材需求；标为充足的有效库存不产生采购缺口。
        demand_terms = defaultdict(dict)
        for index, (day, _, _, needs) in enumerate(choices):
            for key, amount in needs.items():
                if amount > 0 and ample.get(key[0], 0) < day:
                    demand_terms[day, key][portion_indices[index]] = amount
        purchases, costs, waste, risk = build_inventory(
            model, demand_terms, stock, entries, days, budget, capacity,
            config.get("ingredient_loss_rates"),
        )
        preference = {i: preference_scores.get(recipe["id"], 0.0)
                      for i, (_, _, recipe, _) in enumerate(choices)}
        # 合并采购、报废、临期、营养和偏好项，采购预算独立计算。
        objective_terms = dict(costs)
        for weight, terms in (
            (weights["waste"], waste), (weights["risk"], risk),
            (weights["nutrition"], deviations), (-weights["preference"], preference),
        ):
            objective_terms.update({i: weight * value for i, value in terms.items()})
        model.objective.set_linear(list(objective_terms.items()))
        if max(model.variables.get_num(), model.linear_constraints.get_num()) > 1000:
            raise RuntimeError("当前样例超过社区版上限，请减少每日候选菜谱数")
        model_info = {"version": model.get_version(), "variables": model.variables.get_num(),
                      "constraints": model.linear_constraints.get_num()}
        # 先确认求得最优，再提取菜谱份量和各成本分项。
        model.solve()
        model_info["status"] = model.solution.get_status_string()
        if model.solution.get_status() != model.solution.status.MIP_optimal:
            raise RuntimeError("当前候选集未找到已证明最优解，请检查营养目标、预算或扩大候选范围")
        solution = model.solution.get_values()
        chosen_indices = [i for i, value in enumerate(solution[:len(choices)]) if value > 0.5]
        if any(choices[i][1] not in choices[i][2]["mealType"] for i in chosen_indices):
            raise RuntimeError("求解结果出现餐次标签不匹配的菜谱")
        portions = {i: solution[portion_indices[i]] for i in chosen_indices}
        objective = model.solution.get_objective_value()
        def value_of(terms):
            """计算给定线性项在当前解上的值。

            Args:
                terms: 变量索引与系数的映射。

            Returns:
                各变量解与对应系数乘积之和。
            """
            return sum(solution[index] * coefficient for index, coefficient in terms.items())

        actual_cost, waste_loss, end_risk, nutrition_loss, preference_value = (
            value_of(terms) for terms in (costs, waste, risk, deviations, preference)
        )

    # 将求解变量转回菜谱和采购记录，供终端与网页共用。
    menu, purchase_list = [], []
    for i in chosen_indices:
        day, meal, recipe, _ = choices[i]
        menu.append({
            "date": (start + timedelta(days=day - 1)).isoformat(), "meal": meal,
            "role": roles[recipe["id"]], "recipe": recipe, "portion_per_person": portions[i],
        })
    for index, (day, (ingredient, unit), pack) in purchases.items():
        if solution[index] <= 1e-7 or not costs[index]:
            continue
        purchase_list.append({
            "date": (start + timedelta(days=day - 1)).isoformat(),
            "ingredient": catalog[ingredient]["name"], "ingredient_id": ingredient,
            "quantity": solution[index] * pack, "unit": unit,
            "packages": round(solution[index]) if entries[ingredient, unit].get("purchase_pack_quantity") is not None else None,
            "cost_cny": solution[index] * costs[index],
        })
    return {
        "menu": menu, "purchases": purchase_list, "purchase_cost": actual_cost,
        "budget": budget, "waste_loss": waste_loss, "end_risk": end_risk,
        "nutrition_loss": nutrition_loss, "preference_value": preference_value,
        "objective": objective, "model": model_info,
    }


def print_result(result):
    """在终端展示菜单、采购和目标函数结果。

    Args:
        result: 求解器返回的结构化结果。
    """
    info = result["model"]
    print(f"CPLEX {info['version']} | {info['variables']} 个变量，{info['constraints']} 条约束")
    print(f"求解状态：{info['status']}")
    for item in result["menu"]:
        print(f"{item['date']} {MEAL_NAMES[item['meal']]} · {ROLE_NAMES[item['role']]}："
              f"{item['recipe']['name']}，人均 {item['portion_per_person']:.2f} 菜谱份")
    print("新增采购（计价食材）：")
    for item in result["purchases"]:
        pack_text = f"（{item['packages']} 包）" if item["packages"] is not None else ""
        print(f"  {item['date']} {item['ingredient']} {item['quantity']:g} {item['unit']}"
              f"{pack_text}，{item['cost_cny']:.2f} 元")
    budget = result["budget"]
    budget_label = "不限预算" if budget is None else f"上限 {budget:.2f} 元"
    print(f"新增采购总成本 {result['purchase_cost']:.2f} 元（{budget_label}）")
    print(f"报废损失 {result['waste_loss']:.2f} 元，期末风险 {result['end_risk']:.2f} 元，"
          f"营养偏差 {result['nutrition_loss']:.4f}，偏好得分 {result['preference_value']:g}")
    print(f"加权目标值 {result['objective']:.4f}，最优范围为本次候选集")


if __name__ == "__main__":
    main()
