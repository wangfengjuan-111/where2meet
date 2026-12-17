"""为采购和库存批次建立跨期流量模型。"""
from collections import defaultdict

import cplex


def build_inventory(model, demand, stock, entries, horizon, budget, capacity=None, loss_rates=None):
    """添加新增采购、批次消耗、报废和期末风险约束。

    Args:
        model: 要写入变量和约束的 CPLEX 模型。
        demand: 按日期和食材单位索引的线性需求项。
        stock: 现有库存批次，包含最后可用日和数量。
        entries: 食材单位、报价和包装规格。
        horizon: 规划天数。
        budget: 新增采购预算，不限时为 None。
        capacity: 库存容量，未启用时为 None。
        loss_rates: 以食材 ID 索引的单位损失。

    Returns:
        采购变量元数据、采购成本、报废损失和临期风险的四元组。

    Raises:
        ValueError: 包装、采购保质期或启用容量所需的规格无效。
    """
    # 分别记录采购、报废和期末余量变量，供目标函数计价。
    purchases, waste, risk = {}, {}, {}
    amounts_at_start = defaultdict(lambda: defaultdict(float))
    initial_at_start = defaultdict(float)
    rhs = {key: dict(terms) for key, terms in demand.items()}
    costs = {}
    loss_rates = loss_rates or {}

    def variable(integer=False):
        """添加一个非负采购或库存变量。

        Args:
            integer: 是否使用整数变量。

        Returns:
            添加的变量索引。
        """
        index = model.variables.get_num()
        model.variables.add(lb=[0.0], types=["I" if integer else "C"])
        return index

    def row(terms, sense, bound):
        """添加一条库存线性约束。

        Args:
            terms: 各变量的系数。
            sense: CPLEX 约束方向。
            bound: 约束右端常数。
        """
        model.linear_constraints.add(
            lin_expr=[cplex.SparsePair(ind=list(terms), val=list(terms.values()))],
            senses=[sense], rhs=[float(bound)],
        )

    def batch(key, start, expiry, initial=0.0, purchase=None, pack=1.0):
        """建立一个批次从入库到期末余量的守恒关系。

        Args:
            key: 食材 ID 和单位。
            start: 入库日序号。
            expiry: 最后可用日序号。
            initial: 初始入库量。
            purchase: 新采购批次的采购变量索引。
            pack: 一单位采购变量对应的食材量。
        """
        entry = entries[key]
        rho = loss_rates.get(key[0], entry["budget_unit_price_cny"])
        end = min(expiry, horizon)
        volume = entry.get("storage_volume_per_unit")
        if capacity is not None and (volume is None or volume < 0):
            raise ValueError(f"启用库存容量前需填写 {key} 的 storage_volume_per_unit")
        balance = {} if purchase is None else {purchase: -pack}
        used = []
        # 只允许有效期内消耗。日初量扣除此前消耗后计入当天容量。
        for day in range(start, end + 1):
            if capacity is not None:
                initial_at_start[day] += initial * volume
                if purchase is not None:
                    amounts_at_start[day][purchase] += pack * volume
                for index in used:
                    amounts_at_start[day][index] -= volume
            if (day, key) in rhs:
                index = variable()
                rhs[day, key][index] = -1.0
                balance[index] = 1.0
                used.append(index)
        # 批次只保留一个终点余量：到期归报废，未到期归期末风险。
        remainder = variable()
        balance[remainder] = 1.0
        row(balance, "E", initial)
        if expiry <= horizon:
            waste[remainder] = rho
        elif expiry < float("inf"):
            risk[remainder] = rho / (expiry - horizon)

    for key, batches in stock.items():
        for expiry, quantity in batches:
            batch(key, 1, expiry, initial=quantity)

    # 有采购保质期的批次可提前购买，覆盖有效期内之后的需求。
    demand_days = defaultdict(set)
    for day, key in demand:
        demand_days[key].add(day)
    # 有包装规格时买整包；散装按用量连续采购。缺保质期按当日使用。
    for key, days in demand_days.items():
        entry = entries[key]
        pack = entry.get("purchase_pack_quantity")
        pack_price = entry.get("purchase_pack_price_cny")
        if (pack is None) != (pack_price is None) or (pack is not None and (pack <= 0 or pack_price < 0)):
            raise ValueError(f"无效的采购包装规格：{key}")
        life = entry.get("shelf_life_days", 1)
        if type(life) is not int or life < 1:
            raise ValueError(f"采购保质期须为正整数：{key}")
        price = entry["budget_unit_price_cny"] if pack is None else pack_price
        if entry.get("included_in_recipe_cost") is False:
            price = 0.0
        first_days = sorted({start for day in days for start in range(max(1, day - life + 1), day + 1)})
        for day in first_days:
            index = variable(integer=pack is not None)
            size = pack if pack is not None else 1.0
            purchases[index] = (day, key, size)
            costs[index] = price
            if pack is None and life == 1 and capacity is None:
                rhs[day, key][index] = -1.0
            else:
                batch(key, day, day + life - 1, purchase=index, pack=size)

    # 食材需求、总预算与各日期容量分别约束，预算只包含新增采购。
    for terms in rhs.values():
        row(terms, "E", 0)
    if budget is not None:
        row(costs, "L", budget)
    if capacity is not None:
        for day in range(1, horizon + 1):
            row(amounts_at_start[day], "L", capacity - initial_at_start[day])
    return purchases, costs, waste, risk
