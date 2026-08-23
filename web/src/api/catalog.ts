import { ApiError } from "./client";
import type { CatalogOverview, CatalogRow } from "./catalogTypes";
import type { GeometryHit } from "./types";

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

export async function getCatalogOverview(): Promise<CatalogOverview> {
  const response = await fetch("/catalog/overview");
  await assertOk(response);
  return response.json();
}

export async function getCatalogRows(): Promise<CatalogRow[]> {
  const response = await fetch("/catalog/rows");
  await assertOk(response);
  return response.json();
}

export function thumbnailUrl(partId: string): string {
  return `/catalog/thumbnail/${encodeURIComponent(partId)}`;
}

export async function searchSimilarFromCatalog(partId: string, topK: number): Promise<GeometryHit[]> {
  const response = await fetch(`/catalog/${encodeURIComponent(partId)}/similar?top_k=${topK}`);
  await assertOk(response);
  const body: { geometry: GeometryHit[] } = await response.json();
  return body.geometry;
}

export async function saveClassificationOverride(partId: string, partFamily: string): Promise<void> {
  const response = await fetch("/catalog/classifications", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ part_id: partId, part_family: partFamily }),
  });
  await assertOk(response);
}
