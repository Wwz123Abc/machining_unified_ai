// 对应 machining_unified/api/service.py 的 /catalog/* 端点，字段照抄
// storage/data_status.py 的 collect_data_status()/catalog_rows() 输出。

export interface StoreStatus {
  key: string;
  purpose: string;
  count: number | null;
  mtime: string | null;
  error: string | null;
}

export interface CatalogOverview {
  catalog_count: number;
  catalog_mtime: string;
  attributed_count: number;
  stores: StoreStatus[];
  ledger: Record<string, unknown>;
  multimodal_manifest: Record<string, unknown>;
  healthy: boolean;
  issues: string[];
  family_options: string[];
  vendor_category_options: string[];
  // 四层合并"分类"筛选选项（身份为主分类）：[code, label] 元组，
  // 前端按 label 展示、按 code 过滤。
  category_options: [string, string][];
}

export interface CatalogRow {
  part_id: string;
  file_name: string;
  family: string;
  family_code: string;
  source_type: string;
  group: string;
  dims: string;
  bbox_x_mm: number | null;
  bbox_y_mm: number | null;
  bbox_z_mm: number | null;
  faces: number | null;
  has_design: boolean;
  source_file: string;
  shared: string[];
  origin_assembly: string | null;
  is_vendor_part: boolean;
  vendor_category: string | null;
  // 四层合并"分类"（身份为主分类）：display_category 是纯语义标签（不含
  // "（自动）"徽标，那是渲染时按 auto 拼接的展示格式）；category_source 取
  // manual/vendor/prefix/geometry 之一；code 是筛选匹配用的稳定键。
  display_category: string;
  category_source: "manual" | "vendor" | "prefix" | "geometry";
  code: string;
  auto: boolean;
  updated_at: string;
}
