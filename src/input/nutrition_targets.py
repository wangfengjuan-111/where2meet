"""计算菜单优化作业使用的参考营养范围。"""
from statistics import mean

# 热量参考值取自美国膳食指南 2020–2025 附录一。
SOURCE = "https://www.dietaryguidelines.gov/sites/default/files/2021-03/Dietary_Guidelines_for_Americans-2020-2025.pdf#page=146"
ADULT_REFERENCE_KCAL = mean((2000, 2400))  # 取 19 至 30 岁女性与男性的参考值平均数。
ADULT_DEFICIT = 0.10  # 用于课程建模的成人减脂情景假设。
CHILD_REFERENCE_KCAL = (
    (2, 3, 1000, 1000),
    (4, 8, 1200, 1400),
    (9, 13, 1600, 1800),
    (14, 17, 1800, 2200),
)
MEAL_SHARE = {"breakfast": 0.25, "lunch": 0.40, "dinner": 0.35}


def nutrient_ranges(energy, meals, age=None):
    """计算一个年龄组在所选餐次的营养上下限。

    Args:
        energy: 全日参考能量，单位千卡。
        meals: 所选餐次代码。
        age: 儿童年龄，成人传入 None。

    Returns:
        热量和三种宏量营养素的上下限字典。
    """
    share = sum(MEAL_SHARE[meal] for meal in meals)
    lower, upper = (round(energy * share * factor, 2) for factor in (0.90, 1.10))
    # 用膳食能量比例和每克能量将宏量营养素目标换成克数。
    ratios = {
        "protein_g": ((0.20, 0.30) if age is None else
                      (0.05, 0.20) if age <= 3 else (0.10, 0.30), 4),
        "carbs_g": ((0.45, 0.65), 4),
        "fat_g": ((0.20, 0.35) if age is None else
                  (0.30, 0.40) if age <= 3 else (0.25, 0.35), 9),
    }
    targets = {"min_daily_kcal_per_person": lower, "max_daily_kcal_per_person": upper}
    for metric, ((min_share, max_share), kcal_per_gram) in ratios.items():
        targets[f"min_daily_{metric}_per_person"] = round(lower * min_share / kcal_per_gram, 2)
        targets[f"max_daily_{metric}_per_person"] = round(upper * max_share / kcal_per_gram, 2)
    return targets


def calculate_nutrition(adults, child_ages, meals):
    """为成人和各年龄儿童计算参考营养和份量比例。

    Args:
        adults: 成人人数。
        child_ages: 每名儿童的年龄。
        meals: 所选餐次代码。

    Returns:
        按人数加权的平均目标和分组目标的元组。

    Raises:
        ValueError: 无用餐者或儿童年龄超出支持范围。
    """
    if adults < 0 or adults + len(child_ages) == 0:
        raise ValueError("至少需要一位用餐者。")
    if any(not 2 <= age <= 17 for age in child_ages):
        raise ValueError("儿童年龄须在 2–17 岁之间。")
    groups = []
    if adults:
        groups.append({"group": "adult", "count": adults,
                       "reference_kcal": ADULT_REFERENCE_KCAL,
                       "scenario_kcal": ADULT_REFERENCE_KCAL * (1 - ADULT_DEFICIT)})
    # 同一年龄的儿童共用参考范围，儿童不应用成人的减脂假设。
    for age in sorted(set(child_ages)):
        reference = next(mean((female, male)) for low, high, female, male in CHILD_REFERENCE_KCAL
                         if low <= age <= high)
        groups.append({"group": "child", "age": age, "count": child_ages.count(age),
                       "reference_kcal": reference, "scenario_kcal": reference})
    people = adults + len(child_ages)
    # 以家庭平均能量为一份，让各人群的分餐比例和总人数一致。
    average_energy = sum(g["count"] * g["scenario_kcal"] for g in groups) / people
    for group in groups:
        group["portion_scale"] = group["scenario_kcal"] / average_energy
        group["targets"] = nutrient_ranges(group["scenario_kcal"], meals, group.get("age"))
    # 保留按人数加权的汇总值，便于展示并兼容旧字段。
    average = {key: round(sum(g["count"] * g["targets"][key] for g in groups) / people, 2)
               for key in groups[0]["targets"]}
    return average, groups
