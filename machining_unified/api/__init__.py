"""O5 服务壳：把 services/model_search.py 的检索用例包成 HTTP 接口。

与 app.py（Streamlit UI）是两个独立的入口，共用同一套底层服务函数和
同一份数据（CAD 目录、两套 Chroma 库）。两者可以同时跑，互不干扰——
这里不做任何写操作，只读取已经存在的索引。
"""
