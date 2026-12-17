# 冰箱菜单计划

在项目根目录安装依赖并启动：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run streamlit_app.py
```

在 VS Code 的「运行和调试」中也可以选择「启动冰箱菜单（Streamlit）」。直接运行 Python 文件会出现 `missing ScriptRunContext`，因为页面需要由 Streamlit 启动。

进入页面先查看冰箱库存。可添加当天新购食材及到期日期，也可以直接跳到规划。页面接收日期、人数、儿童年龄、餐次和采购预算。计算使用现有食谱、采购和冰箱库存 JSON。结果包含菜单、做法和缩放后的食材量，各人群每日营养估算及采购 CSV。网页表单按会话保存结果，不覆盖命令行的规划约束文件。求解会按当地日期刷新库存的保质期字段，不会扣减食材库存。

部署入口为 `streamlit_app.py`。运行环境需支持 IBM CPLEX Python 包。菜单规划无需模型 API Key。云端部署前应明确库存的存储和用户隔离，本地数据文件适用于单用户运行。
