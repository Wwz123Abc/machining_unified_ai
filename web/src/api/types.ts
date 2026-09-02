// 与 machining_unified/dto.py 的类型化结果一一对应，字段名直接照抄
// machining_unified/api/service.py 的 _*_hit_to_dict() 序列化输出——
// 那一层已经决定了"外部系统真正用得上什么字段"，这里不重新定义一遍。

export interface GeometryHit {
  part_id: string;
  score: number;
  reasons: string[];
  file_name: string | null;
  source_file: string | null;
  model_group_id: string | null;
  model_group_type: string | null;
  component_count: number | null;
  volume_mm3: number | null;
  updated_at: string | null;
}

export interface HybridHit {
  part_id: string;
  family_label: string;
  score: number;
  vector_score: number;
  lexical_score: number;
  ensemble_score: number;
  family_prior: number;
  evidence: string[];
  functions: string[];
  source_file: string | null;
  retrieval_warning: string | null;
}

export interface VisualHit {
  part_id: string;
  score: number;
  source_file: string | null;
  method: string;
}

// semantic 分支两处都不展示（identical/geometry/hybrid 已经覆盖了
// 用户需要看到的证据；语义结果只用于内部重排和差异说明，2026-08-17
// 起 Streamlit 版就不再单独展示它——见 CLAUDE.md 第 12 节），
// 因此这里不为它定义完整类型，接口层只是原样透传、前端不消费。

export interface MeshPayload {
  vertices: number[];
  indices: number[];
  triangle_count: number;
}

export interface StepSearchResponse {
  identical: GeometryHit[];
  geometry: GeometryHit[];
  semantic: unknown[];
  // 查询文件用完即删（服务端不持久化上传），预览网格随检索结果一次性带回；
  // 网格解析失败时为 null，不影响 identical/geometry 的检索结果本身。
  query_mesh: MeshPayload | null;
}

export interface StructuredQuery {
  part_id: string | null;
  category: string | null;
  attributes: Record<string, string>;
  keywords: string | null;
  raw_category_label: string | null;
}

export interface RerankedHit extends HybridHit {
  reason: string;
}

export interface TextSearchResponse {
  needs_clarification: boolean;
  clarification_question?: string | null;
  hybrid?: HybridHit[];
  families?: string[];
  nl_structured?: StructuredQuery | null;
  nl_note?: string | null;
  reranked?: RerankedHit[] | null;
  rerank_degraded_reason?: string | null;
}

export interface KgRelation {
  relation: string;
  node: string;
}

export interface KgRelationsResponse {
  ready: boolean;
  facts: KgRelation[];
  candidates: KgRelation[];
}

export interface ImageJobSubmitResponse {
  job_id: string;
  status: string;
}

export interface ImageJobStatusResponse {
  job_id: string;
  status: "pending" | "done" | "error";
  result?: VisualHit[];
  error?: string;
}
