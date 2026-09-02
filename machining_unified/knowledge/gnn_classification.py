"""GNN 零件分类（几何兜底的替代实现）。

**范围边界**：只替换 ``knowledge/part_classification.py`` 四层合并分类里
第④层（几何兜底）在**目录构建期**（``scripts/build_cad_catalog.py``）产出的
标签来源，不替换 ``cad/extraction.classify_part_family``——后者仍驱动
检索算法本身（族路由 ``route_engineering_intent``、几何相似度打分
``score_cad_similarity`` 的"零件类型候选一致"项、``hierarchical_retrieve``
的族过滤），这次改动不碰、检索链路零回归。

模型与解析器来自外部项目"3D_STEP_Classification"（GCN，64/32/32 + 注意力
池化，6 类：薄板/卡片/泡棉类、钣金/罩/支架类、杆/销/轴类、极简小件/标准件、
带孔板/弹垫类、回转体/套/环类），2026-08-26 引入。留出测试集（42 个样本）
整体准确率 95.24%（``data/models/gnn_part_classifier/test_results.txt``），
按项目一贯的"必须实测、不能拍数字"原则，这是外部训练产物自带的验证结果，
尚未在本项目 3091 条真实目录上做过独立复核——引入时诚实标注置信度，
低置信度结果仍然只是"候选"，不假装成确定分类。

解析器代码（``_gnn_vendor/Graph_convertion``）是原样搬运，不改动内部逻辑；
用 ``utf-8``/``errors="replace"`` 读取 STEP 文本，中文实体名可能被替换字符
污染（与 ``CLAUDE.md`` 记录的 OCCT GBK 转义是同一类问题，但这里影响的是
图节点属性文本，不是分类依赖的拓扑结构，暂不视为需要修复的缺陷）。
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from machining_unified.config.paths import GNN_CLASSIFIER_MODEL_DIR

logger = logging.getLogger(__name__)

_VENDOR_ROOT = Path(__file__).resolve().parent / "_gnn_vendor"
if str(_VENDOR_ROOT) not in sys.path:
    sys.path.insert(0, str(_VENDOR_ROOT))


class _GnnUnavailable(Exception):
    """模型/依赖缺失时的内部标记，调用方据此降级为几何分类，不中断目录构建。"""


@lru_cache(maxsize=1)
def _load_classifier() -> Any:
    """加载一次模型，进程内复用——GCN 权重加载有实际耗时，不能每条记录都重来。"""

    import numpy as np
    import torch
    from torch_geometric.nn import GCNConv

    class _AttentionModule(torch.nn.Module):
        def __init__(self, dim: int) -> None:
            super().__init__()
            self.weight_matrix = torch.nn.Parameter(torch.Tensor(dim, dim))
            torch.nn.init.xavier_uniform_(self.weight_matrix)

        def forward(self, embedding: Any) -> Any:
            global_context = torch.mean(torch.matmul(embedding, self.weight_matrix), dim=0)
            transformed_global = torch.tanh(global_context)
            sigmoid_scores = torch.sigmoid(torch.mm(embedding, transformed_global.view(-1, 1)))
            return torch.mm(torch.t(embedding), sigmoid_scores)

    class _GCN(torch.nn.Module):
        """与训练时完全一致的模型结构（64/32/32 + 注意力池化），不可自行改动。"""

        def __init__(self, feature_dim_size: int, num_classes: int) -> None:
            super().__init__()
            self.convolution_1 = GCNConv(feature_dim_size, 64)
            self.convolution_2 = GCNConv(64, 32)
            self.convolution_3 = GCNConv(32, 32)
            self.attention = _AttentionModule(32)
            self.fully_connected_first = torch.nn.Linear(32, 32)
            self.scoring_layer = torch.nn.Linear(32, num_classes)

        def forward(self, adj: Any, features: Any) -> Any:
            x = torch.relu(self.convolution_1(features, adj))
            x = torch.relu(self.convolution_2(x, adj))
            x = torch.relu(self.convolution_3(x, adj))
            pooled = self.attention(x)
            scores = torch.relu(self.fully_connected_first(torch.t(pooled)))
            return torch.log_softmax(self.scoring_layer(scores), dim=1)

    model_dir = GNN_CLASSIFIER_MODEL_DIR
    vocab_path = model_dir / "vocab.json"
    if not vocab_path.is_file():
        raise _GnnUnavailable(f"模型词表不存在：{vocab_path}")
    vocab = json.loads(vocab_path.read_text(encoding="utf-8"))
    class_names: dict[str, str] = vocab["classes"]
    tag2index = {t: i for i, t in enumerate(vocab["tags"])}
    type2tag: dict[str, int] = vocab.get("type2tag", {})
    feat_dim = len(vocab["tags"])
    num_classes = int(vocab["num_classes"])

    model_candidates = sorted((model_dir / "Models").glob("*"), key=lambda p: p.stat().st_mtime)
    model_files = [p for p in model_candidates if p.is_file()]
    if not model_files:
        raise _GnnUnavailable(f"模型权重文件不存在：{model_dir / 'Models'}")
    state = torch.load(model_files[-1], map_location="cpu")
    model = _GCN(feat_dim, num_classes)
    if isinstance(state, torch.nn.Module):
        model = state
    else:
        model.load_state_dict(state)
    model.eval()

    return {
        "model": model,
        "class_names": class_names,
        "tag2index": tag2index,
        "type2tag": type2tag,
        "feat_dim": feat_dim,
        "np": np,
        "torch": torch,
    }


def _step_to_graph(step_path: Path) -> Any:
    from Graph_convertion.Parser.Make_graph import make_graph_simplex_direct

    src_dir = str(step_path.parent.resolve()) + os.sep
    tmp_dir = tempfile.mkdtemp(prefix="gnn_cls_")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            graph = make_graph_simplex_direct(step_path.name, tmp_dir + os.sep, src_dir)
    finally:
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass  # 图缓存文件若已写入同目录，交由系统临时目录清理，不阻塞分类流程。
    return graph


def classify_part_gnn(step_path: str | Path) -> dict[str, Any] | None:
    """对单个 STEP 文件跑 GNN 分类，返回 ``{label, confidence, probabilities, warnings}``。

    失败（模型缺失、解析失败、依赖未安装）时返回 ``None``，调用方必须降级为
    ``classify_part_family`` 的几何兜底，不能让目录构建因为个别文件分类失败而中断——
    与 ``cad/extraction.extract_step_features`` 对 OCP 解析失败的降级原则一致。
    """

    path = Path(step_path)
    try:
        bundle = _load_classifier()
        graph = _step_to_graph(path)
        tag2index = bundle["tag2index"]
        type2tag = bundle["type2tag"]
        np = bundle["np"]
        torch = bundle["torch"]

        id_map = {node: index for index, node in enumerate(graph)}
        feats = np.zeros((len(graph), bundle["feat_dim"]), dtype=np.float32)
        for node in graph:
            node_type = graph.nodes[node].get("type", "?")
            tag = type2tag.get(node_type)
            if tag is not None:
                feats[id_map[node], tag2index[tag]] = 1.0
        edges = []
        for u, v in graph.edges():
            edges.append([id_map[u], id_map[v]])
            edges.append([id_map[v], id_map[u]])
        edge_mat = (
            np.transpose(np.array(edges, dtype=np.int64), (1, 0)) if edges else np.zeros((2, 0), dtype=np.int64)
        )

        warnings: list[str] = []
        known_types = set(type2tag)
        unknown_types = {graph.nodes[node].get("type", "?") for node in graph} - known_types
        if unknown_types:
            warnings.append(f"存在训练词表外的实体类型：{sorted(unknown_types)[:5]}")

        with torch.no_grad():
            scores = bundle["model"](torch.from_numpy(edge_mat), torch.from_numpy(feats))
            probabilities = torch.exp(scores[0]).cpu().numpy()
        predicted = int(np.argmax(probabilities))
        class_names = bundle["class_names"]
        return {
            "label": class_names.get(str(predicted), "?"),
            "confidence": round(float(probabilities[predicted]), 4),
            "probabilities": {
                class_names.get(str(i), str(i)): round(float(p), 4) for i, p in enumerate(probabilities)
            },
            "n_nodes": len(graph),
            "warnings": warnings,
        }
    except _GnnUnavailable as error:
        logger.warning("GNN 分类模型不可用，降级为几何兜底", extra={"source_file": str(path), "reason": str(error)})
        return None
    except Exception:  # noqa: BLE001 - 第三方解析器失败模式不可枚举（同 generate_rag_explanation 的外部依赖边界）
        logger.exception("GNN 零件分类失败，降级为几何兜底", extra={"source_file": str(path)})
        return None


__all__ = ["classify_part_gnn"]
