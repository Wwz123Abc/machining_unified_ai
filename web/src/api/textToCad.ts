export interface CadParamSpec {
  name: string;
  label: string;
  type: "float" | "int" | "bool";
  value: number | boolean;
  default: number | boolean;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
}

export interface CadMeshPart {
  name: string;
  center_norm: [number, number, number];
  vertices: number[];
  indices: number[];
  edges?: number[];
  volume_mm3?: number;
}

export interface CadMeshPayload {
  vertices: number[];
  indices: number[];
  edges?: number[];
  parts?: CadMeshPart[];
  triangle_count?: number;
  scale?: number;
  center?: [number, number, number];
}

export interface CadMetrics {
  is_valid?: boolean;
  bbox_mm?: { x: number; y: number; z: number };
  volume_mm3?: number;
  surface_area_mm2?: number;
  solids?: number;
  faces?: number;
  edges?: number;
  vertices?: number;
  center_of_mass_mm?: [number, number, number];
  holes?: Array<{ diameter: number; depth: number; depth_ratio: number }>;
  sharp_internal_edges?: number;
  build123d_version?: string;
}

export interface DfmCheckItem {
  code: string;
  level: "pass" | "warn" | "fail";
  title: string;
  detail: string;
}

export interface DfmReport {
  score: number;
  status: "pass" | "warn" | "fail";
  est_wall_thickness_mm: number;
  checks: DfmCheckItem[];
}

export interface VersionSummary {
  version: number;
  timestamp?: number;
  note: string;
  bbox_mm?: { x?: number; y?: number; z?: number };
  model_id?: string | null;
  dfm_score?: number | null;
}

export interface SessionSummary {
  session_id: string;
  title: string;
  model_id?: string | null;
  bbox_mm?: { x: number; y: number; z: number } | null;
  dfm_score?: number | null;
  version_count: number;
  updated_at: number;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  timestamp?: number;
  is_error?: boolean;
}

export interface VisualAuditResult {
  enabled: boolean;
  approved: boolean;
  score: number | null;
  summary: string;
  issues: string[];
  model?: string | null;
}

export interface CadSessionState {
  session_id: string;
  title: string;
  model_id?: string | null;
  kb_tags?: string[];
  code: string;
  draft_code?: string;
  build_id?: string | null;
  confirmed_build_id?: string | null;
  preview_synced?: boolean;
  params_schema: CadParamSpec[];
  resolved_params: Record<string, number | boolean>;
  metrics: CadMetrics;
  dfm?: DfmReport | null;
  visual_audit?: VisualAuditResult | null;
  versions?: VersionSummary[];
  current_version?: number;
  exports: {
    step?: boolean;
    stl?: boolean;
    dxf?: boolean;
    py?: boolean;
  };
  build_ms: number;
  attempts?: number;
  error: string | null;
  history: ChatTurn[];
  mesh: CadMeshPayload | null;
}

export interface CadTemplateItem {
  id: string;
  name: string;
  category: string;
  description: string;
  prompt_hint: string;
}

export interface ModelOption {
  id: string;
  label: string;
  provider: string;
  description: string;
  configured: boolean;
  is_default: boolean;
  missing_env_hint: string;
}

export interface EngineStatus {
  build123d_ready: boolean;
  build123d_version: string | null;
  warm_worker?: boolean;
  vlm_visual_critic?: boolean;
  vlm_model?: string | null;
  drawing_vision_ready?: boolean;
  drawing_vlm_model?: string | null;
  llm_configured: boolean;
  llm_model: string | null;
  models?: ModelOption[];
  template_count: number;
}

export interface UploadedDrawingItem {
  image_id: string;
  filename: string;
  width: number;
  height: number;
  size_bytes: number;
  source_type: "image" | "pdf_page";
  page_number?: number | null;
  vector_text_len?: number;
  thumbnail_data_url: string;
}

export interface ExtractDrawingSpecResponse {
  spec_prompt: string;
  extracted_dims: Record<string, unknown>;
  warnings: string[];
  model: string;
  spec_fingerprint: string;
}

export interface SimilarPartHit {
  rank: number;
  part_id: string;
  source_file: string;
  score: number;
  reasons: string[];
  part_family: string;
  bounding_box: Record<string, number>;
  volume_mm3: number | null;
  design_metadata: Record<string, unknown>;
  summary: string;
}

export interface SimilarSearchResponse {
  session_id: string;
  query_summary: string;
  geometry: SimilarPartHit[];
}

export interface ArchiveResponse {
  archived: boolean;
  part_name: string;
  step_path: string;
  size_bytes: number;
  message: string;
}

export interface PickedSurfaceInfo {
  x_mm: number;
  y_mm: number;
  z_mm: number;
  normal_label: string;
  part_name?: string;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let detail = `请求失败（HTTP ${resp.status}）`;
    try {
      const body = await resp.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export function fetchEngineStatus(): Promise<EngineStatus> {
  return requestJson<EngineStatus>("/api/text-to-cad/status");
}

export function fetchTemplates(): Promise<{ templates: CadTemplateItem[] }> {
  return requestJson<{ templates: CadTemplateItem[] }>("/api/text-to-cad/templates");
}

export function fetchSessions(limit = 30): Promise<{ sessions: SessionSummary[] }> {
  return requestJson<{ sessions: SessionSummary[] }>(`/api/text-to-cad/sessions?limit=${limit}`);
}

export function loadSessionById(sessionId: string): Promise<CadSessionState> {
  return requestJson<CadSessionState>(`/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}`);
}

export function deleteSessionById(sessionId: string): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(`/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export function createFromTemplate(templateId: string): Promise<CadSessionState> {
  return requestJson<CadSessionState>(`/api/text-to-cad/templates/${encodeURIComponent(templateId)}`, {
    method: "POST",
  });
}

export function generateCadModel(
  prompt: string,
  sessionId?: string | null,
  modelId?: string | null,
): Promise<CadSessionState> {
  return requestJson<CadSessionState>("/api/text-to-cad/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt, session_id: sessionId || null, model_id: modelId || null }),
  });
}

export function refineCadPrompt(
  prompt: string,
  sessionId?: string | null,
  modelId?: string | null,
): Promise<{ refined_prompt: string; model_id: string; kb_tags: string[] }> {
  return requestJson<{ refined_prompt: string; model_id: string; kb_tags: string[] }>(
    "/api/text-to-cad/refine-prompt",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, session_id: sessionId || null, model_id: modelId || null }),
    },
  );
}

export interface EnterpriseMetrics {
  window_days: number;
  generations: {
    total: number;
    success: number;
    first_shot_success: number;
    self_healed_success: number;
    failed: number;
    success_rate_pct: number | null;
    first_shot_rate_pct: number | null;
  };
  rebuilds: number;
  archives: number;
  latency_ms: {
    avg_build_ms: number | null;
    avg_llm_ms: number | null;
  };
  tokens: {
    prompt: number;
    completion: number;
    total: number;
  };
  storage: {
    session_count: number;
    disk_usage_mb: number;
  };
  by_model: Record<string, { total: number; ok: number; first_shot: number; tokens: number }>;
}

export function fetchEnterpriseMetrics(windowDays = 30): Promise<EnterpriseMetrics> {
  return requestJson<EnterpriseMetrics>(`/api/text-to-cad/metrics?window_days=${windowDays}`);
}

export function triggerSessionCleanup(): Promise<{ removed: number; remaining: number }> {
  return requestJson<{ removed: number; remaining: number }>("/api/text-to-cad/maintenance/cleanup", {
    method: "POST",
  });
}

export interface SkippedPdfPageInfo {
  filename: string;
  total_pages: number;
  included_pages: number[];
  skipped_pages: number[];
  reason: string;
}

export interface UploadDrawingsResponse {
  images: UploadedDrawingItem[];
  count: number;
  skipped_pages?: SkippedPdfPageInfo[];
  skipped_files?: string[];
}

export async function uploadDrawingFiles(
  files: File[],
  existingCount = 0,
): Promise<UploadDrawingsResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file, file.name);
  }
  form.append("existing_count", String(existingCount));
  return requestJson<UploadDrawingsResponse>("/api/text-to-cad/upload-drawings", {
    method: "POST",
    body: form,
  });
}

export function extractDrawingSpec(
  imageIds: string[],
  userText = "",
  sessionId?: string | null,
): Promise<ExtractDrawingSpecResponse> {
  return requestJson<ExtractDrawingSpecResponse>("/api/text-to-cad/extract-drawing-spec", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      image_ids: imageIds,
      user_text: userText,
      session_id: sessionId || null,
    }),
  });
}

export async function generateCadModelStream(
  prompt: string,
  sessionId: string | null | undefined,
  modelId: string | null | undefined,
  onEvent: (ev: { stage: string; message?: string; chars?: number; session?: CadSessionState; error?: string }) => void,
  options?: {
    referenceImageIds?: string[];
    extractedDims?: Record<string, unknown> | null;
  },
): Promise<CadSessionState> {
  const payload: Record<string, unknown> = {
    prompt,
    session_id: sessionId || null,
    model_id: modelId || null,
  };
  if (options?.referenceImageIds && options.referenceImageIds.length > 0) {
    payload.reference_image_ids = options.referenceImageIds;
  }
  if (options?.extractedDims) {
    payload.extracted_dims = options.extractedDims;
  }
  const resp = await fetch("/api/text-to-cad/generate-stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok || !resp.body) {
    let detail = `请求失败（HTTP ${resp.status}）`;
    try {
      const body = await resp.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let finalSession: CadSessionState | null = null;

  const processChunk = (part: string) => {
    const line = part.trim();
    if (!line.startsWith("data:")) return;
    const jsonStr = line.slice(5).trim();
    if (!jsonStr) return;
    const ev = JSON.parse(jsonStr);
    onEvent(ev);
    if (ev.stage === "error") {
      throw new Error(ev.error || "流式建模失败");
    }
    if (ev.stage === "done" && ev.session) {
      finalSession = ev.session as CadSessionState;
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      buffer += decoder.decode();
      if (buffer.trim()) {
        for (const part of buffer.split(/\r?\n\r?\n/)) {
          processChunk(part);
        }
      }
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() || "";
    for (const part of parts) {
      processChunk(part);
    }
  }
  if (!finalSession) {
    throw new Error("服务端流式连接中断，未返回最终模型结果");
  }
  return finalSession;
}

export function rebuildCadSession(
  sessionId: string,
  payload: { params?: Record<string, number | boolean>; code?: string; preview_only?: boolean },
  signal?: AbortSignal,
): Promise<CadSessionState> {
  return requestJson<CadSessionState>(`/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/rebuild`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export function getDeliveryPackageUrl(sessionId: string): string {
  return `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/download-package`;
}

export function revertSessionVersion(sessionId: string, version: number): Promise<CadSessionState> {
  return requestJson<CadSessionState>(
    `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/revert/${version}`,
    { method: "POST" },
  );
}

export function archiveSession(sessionId: string, partName?: string): Promise<ArchiveResponse> {
  return requestJson<ArchiveResponse>(`/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/archive`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ part_name: partName || null }),
  });
}

export function searchSimilarParts(sessionId: string, topK = 8): Promise<SimilarSearchResponse> {
  return requestJson<SimilarSearchResponse>(
    `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/search-similar?top_k=${topK}`,
    { method: "POST" },
  );
}

export function getDownloadUrl(sessionId: string, fmt: "step" | "stl" | "dxf" | "svg" | "py"): string {
  return `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/download/${fmt}`;
}

export function getDrawingPreviewUrl(sessionId: string): string {
  return `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/drawing.svg?t=${Date.now()}`;
}

export function getInspectionPngUrl(sessionId: string, ts?: number): string {
  return `/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/inspection.png?t=${ts ?? Date.now()}`;
}

export function runVisualAudit(sessionId: string): Promise<CadSessionState> {
  return requestJson<CadSessionState>(`/api/text-to-cad/sessions/${encodeURIComponent(sessionId)}/visual-audit`, {
    method: "POST",
  });
}

// ---- 外观概念 3D（自由曲面 / PBR GLB） ----

export interface ConceptProviderOption {
  id: string;
  label: string;
  description: string;
  configured: boolean;
  is_default: boolean;
  missing_env_hint: string;
}

export interface ConceptJobState {
  job_id: string;
  title: string;
  prompt: string;
  style: string;
  provider: string;
  provider_label: string;
  status: "pending" | "running" | "succeeded" | "failed";
  progress: number;
  glb_ready: boolean;
  glb_url: string | null;
  size_bytes: number;
  elapsed_ms: number;
  error: string | null;
  created_at: number;
  updated_at: number;
}

export function fetchConceptProviders(): Promise<{ providers: ConceptProviderOption[] }> {
  return requestJson<{ providers: ConceptProviderOption[] }>("/api/text-to-cad/concept/providers");
}

export function submitConceptGenerate(
  prompt: string,
  provider?: string | null,
  style = "",
): Promise<ConceptJobState> {
  return requestJson<ConceptJobState>("/api/text-to-cad/concept/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt, provider: provider || null, style }),
  });
}

export function fetchConceptJob(jobId: string): Promise<ConceptJobState> {
  return requestJson<ConceptJobState>(`/api/text-to-cad/concept/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchConceptJobs(limit = 30): Promise<{ jobs: ConceptJobState[] }> {
  return requestJson<{ jobs: ConceptJobState[] }>(`/api/text-to-cad/concept/jobs?limit=${limit}`);
}

export function deleteConceptJobById(jobId: string): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(`/api/text-to-cad/concept/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
}
