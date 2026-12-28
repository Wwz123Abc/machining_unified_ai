"""Text-to-CAD 参数化建模模块（参考 earthtojake/text-to-cad 架构）。

核心设计：
- 代码驱动的 B-Rep 参数化建模（Python + build123d / OpenCASCADE 内核），而非无约束网格猜测；
- 声明式 PARAMS 字典 + build(params) 约定，前端自动生成参数滑块，调参重算不走 LLM；
- 独立子进程沙箱执行（静态 AST 白名单 + 超时隔离），避免原生几何内核与主进程冲突；
- 多轮自然语言对话 + 执行报错自动修复闭环；
- 导出 STEP / STL / DXF / .py，并可直接联动现有零件库做几何相似件检索。
"""
