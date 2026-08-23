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
  updated_at: string;
}
