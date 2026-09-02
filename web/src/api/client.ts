import type {
  ImageJobStatusResponse,
  ImageJobSubmitResponse,
  KgRelationsResponse,
  StepSearchResponse,
  TextSearchResponse,
  VisualHit,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function readErrorDetail(response: Response): Promise<string> {
  try {
    const body = await response.json();
    return body?.detail || `请求失败（状态码 ${response.status}）`;
  } catch {
    return `请求失败（状态码 ${response.status}）`;
  }
}

async function assertOk(response: Response): Promise<void> {
  if (!response.ok) {
    throw new ApiError(response.status, await readErrorDetail(response));
  }
}

export async function searchText(
  query: string,
  topK: number,
  nlEnabled: boolean,
  rerankEnabled: boolean,
  category?: string | null,
): Promise<TextSearchResponse> {
  const response = await fetch("/search/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      top_k: topK,
      nl_enabled: nlEnabled,
      rerank_enabled: rerankEnabled,
      category: category || null,
    }),
  });
  await assertOk(response);
  return response.json();
}

export async function clarifyTextSearch(
  originalQuery: string,
  supplement: string,
  nlEnabled: boolean,
  topK: number,
): Promise<TextSearchResponse> {
  const response = await fetch("/search/text/clarify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ original_query: originalQuery, supplement, nl_enabled: nlEnabled, top_k: topK }),
  });
  await assertOk(response);
  return response.json();
}

export async function getKgRelations(partId: string): Promise<KgRelationsResponse> {
  const response = await fetch(`/kg/${encodeURIComponent(partId)}`);
  await assertOk(response);
  return response.json();
}

export async function searchStep(file: File, topK: number): Promise<StepSearchResponse> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`/search/step?top_k=${topK}`, { method: "POST", body: form });
  await assertOk(response);
  return response.json();
}

// 结果反馈闭环（数据补齐与试运行实施方案 D5）：把"这条不对"落到
// data/runtime/feedback.json，供试运行阶段人工翻阅归因，不做审批/统计面板。
export async function submitFeedback(partId: string, query: string, resultSnapshot: unknown, reason: string): Promise<void> {
  const response = await fetch("/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ part_id: partId, query, result_snapshot: resultSnapshot, reason }),
  });
  await assertOk(response);
}

async function submitImageSearch(file: File, topK: number): Promise<string> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`/search/image?top_k=${topK}`, { method: "POST", body: form });
  await assertOk(response);
  const body: ImageJobSubmitResponse = await response.json();
  return body.job_id;
}

async function pollImageJob(jobId: string): Promise<ImageJobStatusResponse> {
  const response = await fetch(`/jobs/${encodeURIComponent(jobId)}`);
  await assertOk(response);
  return response.json();
}

// 图片检索单次 14~34 秒（见 api/service.py 模块注释），走异步任务模式：
// 提交后拿 job_id，轮询到 done/error。90s 超时与后端 tests/test_api_service.py
// 的验收窗口一致，不是随意取的数字。
const IMAGE_JOB_POLL_INTERVAL_MS = 1500;
const IMAGE_JOB_TIMEOUT_MS = 90_000;

export async function searchImage(
  file: File,
  topK: number,
  onStatusChange?: (status: "submitting" | "pending") => void,
): Promise<VisualHit[]> {
  onStatusChange?.("submitting");
  const jobId = await submitImageSearch(file, topK);
  onStatusChange?.("pending");
  const deadline = Date.now() + IMAGE_JOB_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const status = await pollImageJob(jobId);
    if (status.status === "done") return status.result ?? [];
    if (status.status === "error") throw new Error(status.error || "图片检索失败");
    await new Promise((resolve) => setTimeout(resolve, IMAGE_JOB_POLL_INTERVAL_MS));
  }
  throw new Error("图片检索超时（90 秒未完成）");
}
