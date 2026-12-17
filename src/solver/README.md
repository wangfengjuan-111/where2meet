运行 `.venv/bin/python src/solver/cplex_demo.py` 求解。模型从 `src/model_data/planning_constraints.json` 读取参数。社区版默认限制候选规模，最优性只适用于所用候选集。

批次库存以消耗量和终点余量表达。任一天的期初量等于入库量减去此前累积消耗，等价于逐日结转。到期未用量计报废，期末仍有效的余量按 `1 / 距到期天数` 计风险。不考虑到期的批次不计临期风险。

可选 JSON 字段：
- `objective_weights` 中 `waste`、`risk`、`nutrition`、`preference` 分别默认 1、0.25、0、0。营养权重为 0 时使用现有硬约束。为正时使用软约束，可在 `nutrition_normalizers` 按 `kcal`、`protein`、`carbs`、`fat` 配置正系数。偏好通过 `recipe_preference_scores` 按菜谱 ID 提供。
- `meal_composition` 中 `dish` 表示菜品总数，也可改成 `meat_dish` 和 `vegetable_dish`。食谱若有 `recipe_role` 则直接使用，否则按名称及配料分类推断。 `meal_portion_bounds` 可按餐次及类别指定人均菜谱份数的 `min`、`max`。
- 采购表的单位明细同时提供 `purchase_pack_quantity` 和 `purchase_pack_price_cny` 时按整数包装购买，否则按连续数量计价。缺 `shelf_life_days` 时，新购食材只在购买日使用。
- `ingredient_loss_rates` 可按食材 ID 指定单位损失，否则用预算单价。 `inventory.capacity` 可启用容量约束，须在相关食材单位明细填 `storage_volume_per_unit`，并将“充足”库存改成可计量数量。
- `excluded_ingredient_ids` 可在 JSON 手动配置已确认的排除食材 ID。录入脚本仍没有忌口或过敏问题。
