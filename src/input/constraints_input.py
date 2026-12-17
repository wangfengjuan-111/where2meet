"""收集固定菜单参数并计算营养目标。"""
import json
import math
import re
import sys
from pathlib import Path

if __package__:
    from .fridge_input import save_json
    from .nutrition_targets import SOURCE, calculate_nutrition
else:
    from fridge_input import save_json
    from nutrition_targets import SOURCE, calculate_nutrition

OUTPUT = Path(__file__).resolve().parents[1] / "model_data" / "planning_constraints.json"
MEALS = {"1": "breakfast", "2": "lunch", "3": "dinner"}
# 固定餐型；求解器按餐次与品类读取配额。
FIXED_COMPOSITION = {
    "breakfast": {"staple": 1, "dish": 1},
    "lunch": {"staple": 1, "meat_dish": 1, "vegetable_dish": 1},
    "dinner": {"staple": 1, "meat_dish": 1, "vegetable_dish": 1},
}
def number(text, integer=False):
    """解析非负金额或正整数。

    Args:
        text: 用户输入。
        integer: 是否要求正整数。

    Returns:
        解析后的数字。

    Raises:
        ValueError: 输入不是所要求范围内的数字。
    """
    try:
        value = int(text) if integer else float(text)
    except ValueError:
        raise ValueError("请输入正整数。" if integer else "请输入非负数字。") from None
    if not math.isfinite(value) or value < (1 if integer else 0):
        raise ValueError("请输入正整数。" if integer else "请输入非负数字。")
    return value


def meal_types(text):
    """将输入编号转换为餐次代码。

    Args:
        text: 以空格或逗号分隔的餐次编号。

    Returns:
        按早餐、午餐、晚餐顺序排列的已选餐次。

    Raises:
        ValueError: 编号无效。
    """
    choices = re.split(r"[，,\s]+", text)
    if any(choice not in MEALS for choice in choices):
        raise ValueError("餐次请输入 1、2、3，用逗号或空格分隔。")
    return [value for key, value in MEALS.items() if key in choices]


def ask(label, parse, default):
    """读取一个允许默认值的终端表单字段。

    Args:
        label: 输入提示。
        parse: 转换和校验函数。
        default: 空输入时返回的值。

    Returns:
        校验通过的值或默认值。
    """
    # 仅在字段无效时重问，空输入直接采用该字段的默认值。
    while True:
        text = input(label).strip()
        if not text:
            return default
        try:
            return parse(text)
        except ValueError as exc:
            print(exc)


def child_ages(text):
    """解析一个或多个儿童年龄。

    Args:
        text: 以逗号、顿号或空格分隔的年龄。

    Returns:
        儿童年龄列表。

    Raises:
        ValueError: 年龄不是 2 至 17 岁之间的整数。
    """
    ages = [number(value, True) for value in re.split(r"[,，、\s]+", text)]
    if any(not 2 <= age <= 17 for age in ages):
        raise ValueError("请输入 2–17 岁的儿童年龄。")
    return ages


def adult_count(text):
    """解析成人数。

    Args:
        text: 用户输入的成人数。

    Returns:
        非负整数成人数。

    Raises:
        ValueError: 输入不是非负整数。
    """
    value = number(text)
    if not value.is_integer():
        raise ValueError("成人数须为非负整数。")
    return int(value)


def build_plan(adults, children, required):
    """构建求解器使用的规划参数。

    Args:
        adults: 成人人数。
        children: 儿童年龄列表。
        required: 包含餐次、人数、天数和预算的配置。

    Returns:
        含固定菜品组合、营养目标及多样性规则的规划字典。
    """
    # 命令行与网页共用同一份营养计算和餐型配置。
    nutrition, groups = calculate_nutrition(adults, children, required["meal_types"])
    composition = {meal: FIXED_COMPOSITION[meal] for meal in required["meal_types"]}
    return {"schema_version": 2, "required": required,
              "meal_composition": composition, "meal_composition_source": "fixed",
              "nutrition_targets": nutrition,
              "nutrition_target_source": SOURCE,
              "nutrition_groups": groups,
              "nutrition_target_scope": "selected_meals_daily_per_person",
              "inventory": {"exclude_expired": True},
              "diversity": {"max_non_staple_per_day": 1, "max_non_staple_per_plan": 2}}


def main():
    """交互录入并保存规划参数。

    Returns:
        退出状态码，零表示成功。
    """
    try:
        # 先取得成人和儿童构成，再录入规划范围与采购预算。
        adults = ask("成人数 [1]：", adult_count, 1)
        children = ask("儿童年龄（2–17 岁，多人用逗号分隔，回车表示无）：", child_ages, [])
        required = {
            "planning_days": ask("规划天数 [3]：", lambda s: number(s, True), 3),
            "people": adults + len(children),
            "meal_types": ask("餐次 1 早餐、2 午餐、3 晚餐 [全部]：", meal_types, list(MEALS.values())),
            "total_budget_cny": ask("采购总预算（元，回车不限制）：", number, None),
        }
        result = build_plan(adults, children, required)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        save_json(OUTPUT, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"已保存到 {OUTPUT}")
        return 0
    except (ValueError, KeyError, OSError, EOFError, KeyboardInterrupt) as exc:
        print(f"录入失败：{exc or '已取消'}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
