<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import CadStudioViewer from "@/components/text2cad/CadStudioViewer.vue";
import {
  archiveSession,
  createFromTemplate,
  deleteConceptJobById,
  deleteSessionById,
  extractDrawingSpec,
  fetchConceptJob,
  fetchConceptJobs,
  fetchConceptProviders,
  fetchEngineStatus,
  fetchEnterpriseMetrics,
  fetchSessions,
  fetchTemplates,
  generateCadModelStream,
  getDeliveryPackageUrl,
  getDownloadUrl,
  getDrawingPreviewUrl,
  getInspectionPngUrl,
  loadSessionById,
  rebuildCadSession,
  refineCadPrompt,
  revertSessionVersion,
  runVisualAudit,
  searchSimilarParts,
  submitConceptGenerate,
  triggerSessionCleanup,
  uploadDrawingFiles,
  type CadSessionState,
  type CadTemplateItem,
  type ConceptJobState,
  type ConceptProviderOption,
  type EngineStatus,
  type EnterpriseMetrics,
  type PickedSurfaceInfo,
  type SessionSummary,
  type SimilarPartHit,
  type UploadedDrawingItem,
} from "@/api/textToCad";

const MATERIALS = [
  { id: "steel45", label: "45号钢", density: 7.85 },
  { id: "al6061", label: "6061铝合金", density: 2.7 },
  { id: "ss304", label: "304不锈钢", density: 7.93 },
  { id: "ht250", label: "HT250灰铸铁", density: 7.2 },
  { id: "pom", label: "POM赛钢", density: 1.41 },
  { id: "pla", label: "PLA/ABS 3D打印", density: 1.24 },
] as const;

const status = ref<EngineStatus | null>(null);
const templates = ref<CadTemplateItem[]>([]);
const session = ref<CadSessionState | null>(null);
const selectedModelId = ref<string>("");
const selectedMaterialId = ref<string>("steel45");

const promptInput = ref("");
const lastRawPrompt = ref("");
const refiningPrompt = ref(false);
const lastErrorDetail = ref("");
const uploadedDrawings = ref<UploadedDrawingItem[]>([]);
const uploadingDrawings = ref(false);
const drawingDragOver = ref(false);
const drawingFileInputRef = ref<HTMLInputElement | null>(null);
const cachedExtractedDims = ref<Record<string, unknown> | null>(null);
const cachedDimsImageKey = ref("");
const cachedDimsPromptSnapshot = ref("");
const cachedDimsSessionKey = ref("");
const drawingWarnings = ref<string[]>([]);
const previewDrawingOpen = ref(false);
const previewDrawingItem = ref<UploadedDrawingItem | null>(null);

interface SessionComposerDraft {
  promptInput: string;
  lastRawPrompt: string;
  uploadedDrawings: UploadedDrawingItem[];
  cachedExtractedDims: Record<string, unknown> | null;
  cachedDimsImageKey: string;
  cachedDimsPromptSnapshot: string;
  cachedDimsSessionKey: string;
  drawingWarnings: string[];
}
const sessionDrafts = new Map<string, SessionComposerDraft>();
let composerEpoch = 0;

function currentDraftKey(sid?: string | null): string {
  const s = sid !== undefined ? sid : session.value?.session_id;
  return s || "__new__";
}

function saveCurrentComposerDraft() {
  const key = currentDraftKey();
  sessionDrafts.set(key, {
    promptInput: promptInput.value,
    lastRawPrompt: lastRawPrompt.value,
    uploadedDrawings: [...uploadedDrawings.value],
    cachedExtractedDims: cachedExtractedDims.value,
    cachedDimsImageKey: cachedDimsImageKey.value,
    cachedDimsPromptSnapshot: cachedDimsPromptSnapshot.value,
    cachedDimsSessionKey: cachedDimsSessionKey.value,
    drawingWarnings: [...drawingWarnings.value],
  });
}

function restoreComposerDraftFor(sid?: string | null) {
  composerEpoch += 1;
  const draft = sessionDrafts.get(currentDraftKey(sid));
  if (draft) {
    promptInput.value = draft.promptInput;
    lastRawPrompt.value = draft.lastRawPrompt;
    uploadedDrawings.value = [...draft.uploadedDrawings];
    cachedExtractedDims.value = draft.cachedExtractedDims;
    cachedDimsImageKey.value = draft.cachedDimsImageKey;
    cachedDimsPromptSnapshot.value = draft.cachedDimsPromptSnapshot;
    cachedDimsSessionKey.value = draft.cachedDimsSessionKey;
    drawingWarnings.value = [...draft.drawingWarnings];
  } else {
    promptInput.value = "";
    lastRawPrompt.value = "";
    uploadedDrawings.value = [];
    cachedExtractedDims.value = null;
    cachedDimsImageKey.value = "";
    cachedDimsPromptSnapshot.value = "";
    cachedDimsSessionKey.value = "";
    drawingWarnings.value = [];
  }
}
const codeDraft = ref("");
const paramValues = ref<Record<string, number | boolean>>({});
const activeRightTab = ref<"params" | "dfm" | "code" | "versions" | "similar">("params");

const generating = ref(false);
const streamStage = ref<"drawing" | "kb" | "llm" | "compile" | "vlm" | "repair">("kb");
const streamStageText = ref("");
const templatePopoverOpen = ref(false);
const rebuilding = ref(false);
const searchingSimilar = ref(false);
const archiving = ref(false);
const auditingVisual = ref(false);
const inspectionImgTs = ref(Date.now());
const inspectionModalOpen = ref(false);
const inspectionImgFailed = ref(false);

const activeStreamSteps = computed(() => {
  const base = [
    { key: "kb", label: "国标检索" },
    { key: "llm", label: "代码生成" },
    { key: "compile", label: "内核编译" },
    { key: "vlm", label: "视觉审图" },
  ];
  if (uploadedDrawings.value.length > 0 || streamStage.value === "drawing") {
    return [{ key: "drawing", label: "工程图识图" }, ...base];
  }
  return base;
});

const streamStepIndex = computed(() => {
  const steps = activeStreamSteps.value;
  if (streamStage.value === "repair") {
    const idx = steps.findIndex((s) => s.key === "compile");
    return idx >= 0 ? idx : 0;
  }
  const idx = steps.findIndex((s) => s.key === streamStage.value);
  return idx >= 0 ? idx : 0;
});

const streamStageBadge = computed(() => {
  const map: Record<string, string> = {
    drawing: "VLM 工程图精读",
    kb: "国标知识检索",
    llm: "参数化建模编码",
    compile: "OCCT 热核编译",
    vlm: "VLM 四视图审图",
    repair: "自动几何纠错",
  };
  return map[streamStage.value] || "处理中";
});

function formatChatContent(raw: string): string {
  if (!raw) return "";
  return raw
    .split(/\r?\n/)
    .map((line) =>
      line
        .trim()
        .replace(/^#{1,6}\s*/, "")
        .replace(/\*\*(.*?)\*\*/g, "$1")
        .replace(/__(.*?)__/g, "$1")
        .replace(/`/g, "")
        .replace(/^[-*]\s+/, "• "),
    )
    .filter((line) => line !== "" && line !== "---" && line !== "***")
    .join("\n");
}
const similarHits = ref<SimilarPartHit[]>([]);
const similarSummary = ref("");
const chatScrollEl = ref<HTMLDivElement | null>(null);

// 点选表面状态（Pillar 3）
const pickedSurface = ref<PickedSurfaceInfo | null>(null);

// 四视图工程图弹窗（Pillar 4）
const drawingModalOpen = ref(false);
const drawingUrl = ref("");

// 历史会话抽屉（Pillar 5）
const historyDrawerOpen = ref(false);
const savedSessions = ref<SessionSummary[]>([]);
const loadingHistory = ref(false);

// 双引擎模式：cad = 精密机械 B-Rep；concept = 外观概念自由曲面 3D (GLB)
const studioMode = ref<"cad" | "concept">("cad");

// 外观概念 3D 状态
const conceptProviders = ref<ConceptProviderOption[]>([]);
const selectedConceptProvider = ref<string>("");
const conceptPrompt = ref("");
const conceptStyle = ref("工业磨砂质感");
const conceptStyles = ["工业磨砂质感", "拉丝金属质感", "概念灰模", "写实外观"];
const conceptJob = ref<ConceptJobState | null>(null);
const conceptSubmitting = ref(false);
const savedConceptJobs = ref<ConceptJobState[]>([]);
const historyTab = ref<"cad" | "concept">("cad");
let conceptPollTimer: number | null = null;

// 企业级监控指标弹窗
const metricsModalOpen = ref(false);
const enterpriseMetrics = ref<EnterpriseMetrics | null>(null);
const loadingMetrics = ref(false);

// 全屏沉浸模式 + 侧边栏/底部工具栏收缩态
const studioRootEl = ref<HTMLDivElement | null>(null);
const isFullscreen = ref(false);
const leftCollapsed = ref(false);
const rightCollapsed = ref(false);
const hudCollapsed = ref(false);

const isZenMode = computed(() => leftCollapsed.value && rightCollapsed.value && hudCollapsed.value);

const studioGridStyle = computed(() => {
  const cols: string[] = [];
  if (!leftCollapsed.value) cols.push("minmax(340px, 385px)");
  cols.push("minmax(400px, 1fr)");
  if (!rightCollapsed.value) cols.push("minmax(310px, 345px)");
  return { gridTemplateColumns: cols.join(" ") };
});

function toggleZenMode() {
  const next = !isZenMode.value;
  leftCollapsed.value = next;
  rightCollapsed.value = next;
  hudCollapsed.value = next;
}

async function toggleFullscreen() {
  if (!isFullscreen.value) {
    isFullscreen.value = true;
    try {
      // 对 documentElement 全屏而非子容器，确保 Element Plus 下拉框/弹窗/抽屉/提示全部位于全屏顶层之上
      if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
        await document.documentElement.requestFullscreen();
      }
    } catch {
      // 浏览器限制原生全屏时，自动退化为固定全视口覆盖模式
    }
  } else {
    isFullscreen.value = false;
    try {
      if (document.fullscreenElement && document.exitFullscreen) {
        await document.exitFullscreen();
      }
    } catch {
      // ignore
    }
  }
}

function onFullscreenChange() {
  if (!document.fullscreenElement && isFullscreen.value) {
    isFullscreen.value = false;
  }
}

function onGlobalKeydown(ev: KeyboardEvent) {
  if (ev.key === "Escape" && isFullscreen.value && !document.fullscreenElement) {
    isFullscreen.value = false;
  }
}

const LAST_SESSION_KEY = "t2c_last_session_id";
let rebuildAbortCtrl: AbortController | null = null;
let rebuildDebounceTimer: number | null = null;

const isConceptRunning = computed(
  () =>
    conceptSubmitting.value ||
    conceptJob.value?.status === "pending" ||
    conceptJob.value?.status === "running",
);
const isBusy = computed(() => generating.value || rebuilding.value || isConceptRunning.value);

const currentMaterial = computed(
  () => MATERIALS.find((m) => m.id === selectedMaterialId.value) || MATERIALS[0],
);

const estimatedWeightText = computed(() => {
  const volMm3 = session.value?.metrics?.volume_mm3;
  if (!volMm3 || !Number.isFinite(volMm3)) return "-";
  const grams = (volMm3 / 1000) * currentMaterial.value.density;
  return grams >= 1000 ? `${(grams / 1000).toFixed(2)} kg` : `${grams.toFixed(1)} g`;
});

const stockBlankText = computed(() => {
  const bb = session.value?.metrics?.bbox_mm;
  if (!bb) return "-";
  return `${Math.ceil(bb.x + 6)}×${Math.ceil(bb.y + 6)}×${Math.ceil(bb.z + 6)}`;
});

function syncFromSession(next: CadSessionState) {
  session.value = next;
  codeDraft.value = next.draft_code || next.code || "";
  pickedSurface.value = null;
  inspectionImgTs.value = Date.now();
  inspectionImgFailed.value = false;
  try {
    localStorage.setItem(LAST_SESSION_KEY, next.session_id);
  } catch {
    // ignore storage errors
  }
  const values: Record<string, number | boolean> = {};
  for (const item of next.params_schema || []) {
    values[item.name] = item.value;
  }
  paramValues.value = values;
  nextTick(() => {
    if (chatScrollEl.value) {
      chatScrollEl.value.scrollTop = chatScrollEl.value.scrollHeight;
    }
  });
}

async function refreshHistoryList() {
  loadingHistory.value = true;
  try {
    const [cadRes, conceptRes] = await Promise.all([fetchSessions(40), fetchConceptJobs(40)]);
    savedSessions.value = cadRes.sessions || [];
    savedConceptJobs.value = conceptRes.jobs || [];
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : "加载历史会话失败");
  } finally {
    loadingHistory.value = false;
  }
}

function stopConceptPolling() {
  if (conceptPollTimer !== null) {
    window.clearInterval(conceptPollTimer);
    conceptPollTimer = null;
  }
}

function startConceptPolling(jobId: string) {
  stopConceptPolling();
  conceptPollTimer = window.setInterval(async () => {
    try {
      const updated = await fetchConceptJob(jobId);
      conceptJob.value = updated;
      if (updated.status === "succeeded") {
        stopConceptPolling();
        ElMessage.success("外观概念 3D 模型生成完成");
      } else if (updated.status === "failed") {
        stopConceptPolling();
        ElMessage.error(updated.error || "外观概念 3D 生成失败");
      }
    } catch {
      stopConceptPolling();
    }
  }, 2500);
}

async function onGenerateConcept() {
  const text = conceptPrompt.value.trim();
  if (!text || isBusy.value) return;
  conceptSubmitting.value = true;
  try {
    const job = await submitConceptGenerate(text, selectedConceptProvider.value || null, conceptStyle.value);
    conceptJob.value = job;
    ElMessage.info("已提交外观概念 3D 生成任务，正在渲染...");
    startConceptPolling(job.job_id);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    conceptSubmitting.value = false;
  }
}

function onSelectHistoryConcept(job: ConceptJobState) {
  studioMode.value = "concept";
  conceptJob.value = job;
  historyDrawerOpen.value = false;
  if (job.status === "pending" || job.status === "running") {
    startConceptPolling(job.job_id);
  }
}

async function onDeleteHistoryConcept(job: ConceptJobState) {
  try {
    await ElMessageBox.confirm(`确认删除概念 3D 记录「${job.title}」吗？`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
    await deleteConceptJobById(job.job_id);
    if (conceptJob.value?.job_id === job.job_id) {
      stopConceptPolling();
      conceptJob.value = null;
    }
    await refreshHistoryList();
    ElMessage.success("已删除");
  } catch {
    // cancelled
  }
}

function onDownloadConceptGlb() {
  if (!conceptJob.value?.glb_url) return;
  const a = document.createElement("a");
  a.href = conceptJob.value.glb_url;
  a.download = `concept_${conceptJob.value.job_id}.glb`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

async function onOpenHistoryDrawer() {
  historyDrawerOpen.value = true;
  await refreshHistoryList();
}

async function onSelectHistorySession(item: SessionSummary) {
  if (isBusy.value) return;
  saveCurrentComposerDraft();
  rebuilding.value = true;
  try {
    const res = await loadSessionById(item.session_id);
    syncFromSession(res);
    restoreComposerDraftFor(res.session_id);
    similarHits.value = [];
    similarSummary.value = "";
    historyDrawerOpen.value = false;
    ElMessage.success(`已恢复会话「${res.title}」`);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    rebuilding.value = false;
  }
}

async function onDeleteHistorySession(item: SessionSummary) {
  try {
    await ElMessageBox.confirm(`确认删除历史模型「${item.title}」吗？`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
    await deleteSessionById(item.session_id);
    if (session.value?.session_id === item.session_id) {
      onNewSession();
    }
    await refreshHistoryList();
    ElMessage.success("已删除");
  } catch {
    // cancelled
  }
}

async function onLoadTemplate(tpl: CadTemplateItem) {
  if (isBusy.value) return;
  saveCurrentComposerDraft();
  templatePopoverOpen.value = false;
  rebuilding.value = true;
  similarHits.value = [];
  similarSummary.value = "";
  try {
    const res = await createFromTemplate(tpl.id);
    syncFromSession(res);
    restoreComposerDraftFor(res.session_id);
    activeRightTab.value = "params";
    ElMessage.success(`已加载模板「${tpl.name}」`);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    rebuilding.value = false;
  }
}

function showPersistentError(title: string, err: unknown) {
  const msg = err instanceof Error ? err.message : String(err || "未知错误");
  lastErrorDetail.value = `${title}：${msg}`;
  ElMessage.error({
    message: lastErrorDetail.value,
    duration: 8000,
    showClose: true,
  });
}

async function onCopyLastError() {
  if (!lastErrorDetail.value) return;
  try {
    await navigator.clipboard.writeText(lastErrorDetail.value);
    ElMessage.success("已复制报错信息");
  } catch {
    ElMessage.info("请手动选中复制上方报错信息");
  }
}

function onTriggerDrawingPicker() {
  if (isBusy.value || uploadingDrawings.value) return;
  drawingFileInputRef.value?.click();
}

async function handleDrawingFiles(fileList: File[]) {
  if (!fileList.length || isBusy.value || uploadingDrawings.value) return;
  const remaining = 4 - uploadedDrawings.value.length;
  if (remaining <= 0) {
    ElMessage.warning("单次最多上传 4 张工程图，请先移除部分参考图");
    return;
  }
  const reqKey = currentDraftKey();
  const reqEpoch = composerEpoch;
  uploadingDrawings.value = true;
  lastErrorDetail.value = "";
  try {
    const res = await uploadDrawingFiles(fileList, uploadedDrawings.value.length);
    // 防止上传期间切换会话或清空附件导致迟到响应串入当前会话
    if (currentDraftKey() !== reqKey || composerEpoch !== reqEpoch) {
      return;
    }
    if (res.images?.length) {
      uploadedDrawings.value = [...uploadedDrawings.value, ...res.images].slice(0, 4);
      cachedExtractedDims.value = null;
      cachedDimsImageKey.value = "";
      cachedDimsPromptSnapshot.value = "";
      cachedDimsSessionKey.value = "";
      drawingWarnings.value = [];
      ElMessage.success(`已添加 ${res.images.length} 张参考工程图（共 ${uploadedDrawings.value.length}/4 张）`);
    }
    if (res.skipped_pages?.length) {
      const sp = res.skipped_pages[0];
      ElMessage.warning(
        `PDF「${sp.filename}」共 ${sp.total_pages} 页，已采用第 ${sp.included_pages.join(",")} 页，跳过第 ${sp.skipped_pages.join(",")} 页（最多 4 张）`,
      );
    } else if (res.skipped_files?.length) {
      ElMessage.warning(`超出 4 张上限，已忽略：${res.skipped_files.join("、")}`);
    }
  } catch (err) {
    if (currentDraftKey() === reqKey && composerEpoch === reqEpoch) {
      showPersistentError("工程图上传失败", err);
    }
  } finally {
    uploadingDrawings.value = false;
  }
}

async function onDrawingFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement | null;
  const files = input?.files ? Array.from(input.files) : [];
  if (input) input.value = "";
  if (files.length) {
    await handleDrawingFiles(files);
  }
}

async function onComposerPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items;
  if (!items || !items.length) return;
  const imgFiles: File[] = [];
  for (const item of Array.from(items)) {
    if (item.kind === "file" && item.type.startsWith("image/")) {
      const f = item.getAsFile();
      if (f) {
        const ext = item.type.split("/")[1] || "png";
        imgFiles.push(new File([f], `paste_${Date.now()}.${ext}`, { type: f.type }));
      }
    }
  }
  if (imgFiles.length) {
    e.preventDefault();
    await handleDrawingFiles(imgFiles);
  }
}

function onComposerDragOver(e: DragEvent) {
  if (e.dataTransfer?.types?.includes("Files")) {
    e.preventDefault();
    drawingDragOver.value = true;
  }
}

function onComposerDragLeave() {
  drawingDragOver.value = false;
}

async function onComposerDrop(e: DragEvent) {
  drawingDragOver.value = false;
  const files = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
  if (!files.length) return;
  e.preventDefault();
  await handleDrawingFiles(files);
}

function removeUploadedDrawing(imageId: string) {
  composerEpoch += 1;
  uploadedDrawings.value = uploadedDrawings.value.filter((item) => item.image_id !== imageId);
  cachedExtractedDims.value = null;
  cachedDimsImageKey.value = "";
  cachedDimsPromptSnapshot.value = "";
  cachedDimsSessionKey.value = "";
  if (uploadedDrawings.value.length === 0) {
    drawingWarnings.value = [];
  }
}

function clearUploadedDrawings() {
  composerEpoch += 1;
  uploadedDrawings.value = [];
  cachedExtractedDims.value = null;
  cachedDimsImageKey.value = "";
  cachedDimsPromptSnapshot.value = "";
  cachedDimsSessionKey.value = "";
  drawingWarnings.value = [];
}

function openDrawingPreview(item: UploadedDrawingItem) {
  previewDrawingItem.value = item;
  previewDrawingOpen.value = true;
}

async function onRefinePrompt() {
  const text = promptInput.value.trim();
  const hasDrawings = uploadedDrawings.value.length > 0;
  if ((!text && !hasDrawings) || isBusy.value || refiningPrompt.value || uploadingDrawings.value) return;
  const reqKey = currentDraftKey();
  const reqEpoch = composerEpoch;
  refiningPrompt.value = true;
  lastErrorDetail.value = "";
  try {
    if (hasDrawings) {
      const ids = uploadedDrawings.value.map((d) => d.image_id);
      const res = await extractDrawingSpec(ids, text, session.value?.session_id || null);
      if (currentDraftKey() !== reqKey || composerEpoch !== reqEpoch) {
        return;
      }
      if (text) lastRawPrompt.value = text;
      promptInput.value = res.spec_prompt;
      cachedExtractedDims.value = res.extracted_dims || null;
      cachedDimsImageKey.value = ids.join(",");
      cachedDimsPromptSnapshot.value = res.spec_prompt.trim();
      cachedDimsSessionKey.value = reqKey;
      drawingWarnings.value = res.warnings || [];
      ElMessage.success(
        `已完成识图融合（${res.model}），请确认尺寸后点击发送`,
      );
    } else {
      const res = await refineCadPrompt(
        text,
        session.value?.session_id || null,
        selectedModelId.value || null,
      );
      if (currentDraftKey() !== reqKey || composerEpoch !== reqEpoch) {
        return;
      }
      lastRawPrompt.value = text;
      promptInput.value = res.refined_prompt;
      const kbNote = res.kb_tags?.length ? `（已补全：${res.kb_tags.slice(0, 2).join("、")}）` : "";
      ElMessage.success(`提示词已润色${kbNote}，可微调后直接发送`);
    }
  } catch (err) {
    if (currentDraftKey() === reqKey && composerEpoch === reqEpoch) {
      showPersistentError(hasDrawings ? "工程图识图融合失败" : "AI 润色失败", err);
    }
  } finally {
    refiningPrompt.value = false;
  }
}

function onRestoreRawPrompt() {
  if (!lastRawPrompt.value) return;
  promptInput.value = lastRawPrompt.value;
  lastRawPrompt.value = "";
  // 还原原文后必须作废融合缓存，避免发送过期结构化尺寸
  cachedExtractedDims.value = null;
  cachedDimsImageKey.value = "";
  cachedDimsPromptSnapshot.value = "";
  cachedDimsSessionKey.value = "";
}

async function onGenerate() {
  const text = promptInput.value.trim();
  const hasDrawings = uploadedDrawings.value.length > 0;
  if ((!text && !hasDrawings) || isBusy.value || refiningPrompt.value || uploadingDrawings.value) return;
  const reqKey = currentDraftKey();
  lastErrorDetail.value = "";
  generating.value = true;
  const refIds = uploadedDrawings.value.map((d) => d.image_id);
  // 仅当会话、参考图顺序与融合后的文本快照全部一致时才直接复用缓存规格；
  // 若用户手工改过尺寸文字，则不发送过期 cachedExtractedDims，由后端按最新文字+图纸重新融合
  const canReuseCachedDims = Boolean(
    hasDrawings
      && cachedExtractedDims.value
      && cachedDimsSessionKey.value === reqKey
      && cachedDimsImageKey.value === refIds.join(",")
      && cachedDimsPromptSnapshot.value
      && text === cachedDimsPromptSnapshot.value,
  );
  const reusableDims = canReuseCachedDims ? cachedExtractedDims.value : null;
  streamStage.value = hasDrawings && !reusableDims ? "drawing" : "kb";
  streamStageText.value =
    hasDrawings && !reusableDims
      ? `正在精读 ${refIds.length} 张工程图并提取结构化尺寸规格...`
      : "正在连接建模服务并检索国标知识库...";
  similarHits.value = [];
  similarSummary.value = "";
  nextTick(() => {
    if (chatScrollEl.value) {
      chatScrollEl.value.scrollTop = chatScrollEl.value.scrollHeight;
    }
  });
  try {
    const res = await generateCadModelStream(
      text,
      session.value?.session_id || null,
      selectedModelId.value || null,
      (ev) => {
        if (ev.stage && ["drawing", "kb", "llm", "compile", "vlm", "repair"].includes(ev.stage)) {
          streamStage.value = ev.stage as "drawing" | "kb" | "llm" | "compile" | "vlm" | "repair";
        }
        if (ev.message) {
          streamStageText.value = ev.message;
        }
        nextTick(() => {
          if (chatScrollEl.value) {
            chatScrollEl.value.scrollTop = chatScrollEl.value.scrollHeight;
          }
        });
      },
      hasDrawings
        ? { referenceImageIds: refIds, extractedDims: reusableDims }
        : undefined,
    );
    syncFromSession(res);
    if (res.error) {
      // 业务失败时保留用户输入与参考图附件，方便直接微调重试
      lastErrorDetail.value = `建模未通过验收：${res.error}`;
      activeRightTab.value = "code";
      ElMessage.warning({ message: "代码未通过编译或验收，输入与参考图已保留，可直接修改重试", duration: 6000, showClose: true });
    } else {
      lastRawPrompt.value = "";
      promptInput.value = "";
      clearUploadedDrawings();
      sessionDrafts.delete(reqKey);
      if (res.session_id) sessionDrafts.delete(res.session_id);
      activeRightTab.value = res.params_schema?.length ? "params" : "dfm";
      ElMessage.success(`建模完成（耗时 ${Math.round(res.build_ms)} ms）`);
    }
  } catch (err) {
    showPersistentError("任务执行中断", err);
  } finally {
    generating.value = false;
    streamStageText.value = "";
  }
}

let rebuildReqSeq = 0;

function onParamChange() {
  if (!session.value || generating.value) return;
  if (rebuildDebounceTimer !== null) {
    window.clearTimeout(rebuildDebounceTimer);
  }
  rebuildDebounceTimer = window.setTimeout(async () => {
    if (!session.value) return;
    const reqSessionId = session.value.session_id;
    const reqSeq = ++rebuildReqSeq;
    if (rebuildAbortCtrl) rebuildAbortCtrl.abort();
    const ctrl = new AbortController();
    rebuildAbortCtrl = ctrl;
    rebuilding.value = true;
    try {
      // 预览/精算分离：滑块拖动期间走 preview_only 快速重算，点击下载/查重时再按需导出 STEP/STL
      const res = await rebuildCadSession(
        reqSessionId,
        { params: { ...paramValues.value }, preview_only: true },
        ctrl.signal,
      );
      if (reqSeq !== rebuildReqSeq || session.value?.session_id !== reqSessionId) return;
      syncFromSession(res);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (reqSeq !== rebuildReqSeq) return;
      ElMessage.error(err instanceof Error ? err.message : String(err));
    } finally {
      if (reqSeq === rebuildReqSeq) {
        rebuilding.value = false;
      }
    }
  }, 160);
}

async function onResetParams() {
  if (!session.value || isBusy.value) return;
  const defaults: Record<string, number | boolean> = {};
  for (const item of session.value.params_schema || []) {
    defaults[item.name] = item.default;
  }
  paramValues.value = defaults;
  await onParamChange();
}

async function onRunCode() {
  if (!session.value || isBusy.value) return;
  rebuilding.value = true;
  try {
    const res = await rebuildCadSession(session.value.session_id, {
      code: codeDraft.value,
      params: { ...paramValues.value },
    });
    syncFromSession(res);
    ElMessage.success(`代码编译成功（${Math.round(res.build_ms)} ms）`);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    rebuilding.value = false;
  }
}

async function onRevertVersion(version: number) {
  if (!session.value || isBusy.value) return;
  rebuilding.value = true;
  try {
    const res = await revertSessionVersion(session.value.session_id, version);
    syncFromSession(res);
    ElMessage.success(`已回退到版本 v${version}`);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    rebuilding.value = false;
  }
}

function onNewSession() {
  saveCurrentComposerDraft();
  session.value = null;
  codeDraft.value = "";
  paramValues.value = {};
  pickedSurface.value = null;
  similarHits.value = [];
  similarSummary.value = "";
  restoreComposerDraftFor(null);
  try {
    localStorage.removeItem(LAST_SESSION_KEY);
  } catch {
    // ignore
  }
}

function onDownloadPackage() {
  if (!session.value) return;
  const url = getDeliveryPackageUrl(session.value.session_id);
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

async function onOpenMetrics() {
  metricsModalOpen.value = true;
  loadingMetrics.value = true;
  try {
    enterpriseMetrics.value = await fetchEnterpriseMetrics(30);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : "加载监控指标失败");
  } finally {
    loadingMetrics.value = false;
  }
}

async function onCleanupSessions() {
  try {
    const res = await triggerSessionCleanup();
    ElMessage.success(`已清理 ${res.removed} 个过期会话，当前保留 ${res.remaining} 个`);
    enterpriseMetrics.value = await fetchEnterpriseMetrics(30);
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : "清理失败");
  }
}

function onDownload(fmt: "step" | "stl" | "dxf" | "svg" | "py") {
  if (!session.value) return;
  const url = getDownloadUrl(session.value.session_id, fmt);
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

function onOpenDrawing() {
  if (!session.value) return;
  drawingUrl.value = `${getDrawingPreviewUrl(session.value.session_id)}&r=${Date.now()}`;
  drawingModalOpen.value = true;
}

async function onRunVisualAudit() {
  if (!session.value || auditingVisual.value || isBusy.value) return;
  auditingVisual.value = true;
  try {
    const updated = await runVisualAudit(session.value.session_id);
    syncFromSession(updated);
    inspectionImgTs.value = Date.now();
    const va = updated.visual_audit;
    if (va?.enabled && va.score != null) {
      ElMessage.success(`四视图视觉审图完成：${va.score} 分`);
    } else if (va?.summary) {
      ElMessage.warning(va.summary);
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : "四视图视觉审图失败");
  } finally {
    auditingVisual.value = false;
  }
}

async function onArchive() {
  if (!session.value || archiving.value) return;
  try {
    const { value } = await ElMessageBox.prompt(
      "输入归档零件名称/图号（将保存 STEP 与参数化源码到企业样本库 text_to_cad 目录）：",
      "归档入样本库",
      {
        inputValue: session.value.title || `T2C_${session.value.session_id}`,
        confirmButtonText: "确认归档",
        cancelButtonText: "取消",
      },
    );
    archiving.value = true;
    const res = await archiveSession(session.value.session_id, value);
    ElMessage.success(res.message);
  } catch (err) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(err instanceof Error ? err.message : String(err));
    }
  } finally {
    archiving.value = false;
  }
}

async function onSearchSimilar() {
  if (!session.value || searchingSimilar.value) return;
  searchingSimilar.value = true;
  rightCollapsed.value = false;
  activeRightTab.value = "similar";
  try {
    const res = await searchSimilarParts(session.value.session_id, 8);
    similarHits.value = res.geometry || [];
    similarSummary.value = res.query_summary || "";
    if (!similarHits.value.length) {
      ElMessage.info("零件库中未找到几何高度相似的零件");
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : String(err));
  } finally {
    searchingSimilar.value = false;
  }
}

function onSurfacePick(info: PickedSurfaceInfo) {
  pickedSurface.value = info;
  if (leftCollapsed.value) {
    leftCollapsed.value = false;
  }
}

function onInsertPickedReference() {
  if (!pickedSurface.value) return;
  const p = pickedSurface.value;
  const tag = `@cad[坐标=(${p.x_mm}, ${p.y_mm}, ${p.z_mm})mm, 位置=${p.normal_label}] `;
  promptInput.value = `${tag}${promptInput.value}`;
}

function formatVolumeCm3(mm3?: number): string {
  if (!mm3 || !Number.isFinite(mm3)) return "-";
  return (mm3 / 1000).toFixed(2);
}

function formatTime(ts?: number): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function onPromptKeydown(ev: KeyboardEvent) {
  if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault();
    onGenerate();
  }
}

function closeTemplatePopover() {
  templatePopoverOpen.value = false;
}

onMounted(async () => {
  document.addEventListener("fullscreenchange", onFullscreenChange);
  window.addEventListener("keydown", onGlobalKeydown);
  document.addEventListener("click", closeTemplatePopover);
  try {
    const [st, tplRes, provRes] = await Promise.all([
      fetchEngineStatus(),
      fetchTemplates(),
      fetchConceptProviders(),
    ]);
    status.value = st;
    templates.value = tplRes.templates || [];
    conceptProviders.value = provRes.providers || [];
    const defaultModel = st.models?.find((m) => m.is_default && m.configured) || st.models?.find((m) => m.configured);
    if (defaultModel) {
      selectedModelId.value = defaultModel.id;
    }
    const defaultProv =
      conceptProviders.value.find((p) => p.is_default && p.configured) ||
      conceptProviders.value.find((p) => p.configured) ||
      conceptProviders.value[0];
    if (defaultProv) {
      selectedConceptProvider.value = defaultProv.id;
    }
    // 刷新页面后自动恢复上一次编辑中的会话，避免工作丢失
    const lastId = localStorage.getItem(LAST_SESSION_KEY);
    if (lastId) {
      loadSessionById(lastId)
        .then((s) => syncFromSession(s))
        .catch(() => localStorage.removeItem(LAST_SESSION_KEY));
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : "无法获取 Text-to-CAD 服务状态");
  }
});

onBeforeUnmount(() => {
  stopConceptPolling();
  if (rebuildDebounceTimer !== null) {
    window.clearTimeout(rebuildDebounceTimer);
    rebuildDebounceTimer = null;
  }
  if (rebuildAbortCtrl) {
    rebuildAbortCtrl.abort();
    rebuildAbortCtrl = null;
  }
  document.removeEventListener("fullscreenchange", onFullscreenChange);
  window.removeEventListener("keydown", onGlobalKeydown);
  document.removeEventListener("click", closeTemplatePopover);
});
</script>

<template>
  <div
    ref="studioRootEl"
    class="t2c-studio"
    :class="{ 't2c-studio--fullscreen': isFullscreen }"
    :style="studioGridStyle"
  >
    <!-- 左栏：精简紧凑顶栏 + 宽敞对话区 + 底部输入（可收缩） -->
    <aside v-show="!leftCollapsed" class="t2c-pane t2c-pane--left">
      <div class="left-topbar">
        <div class="mode-switch">
          <button
            type="button"
            class="mode-switch__btn"
            :class="{ active: studioMode === 'cad' }"
            @click="studioMode = 'cad'"
          >
            精密 CAD
          </button>
          <button
            type="button"
            class="mode-switch__btn"
            :class="{ active: studioMode === 'concept' }"
            @click="studioMode = 'concept'"
          >
            概念 3D
          </button>
        </div>
        <div class="header-actions">
          <button type="button" class="icon-pill" :disabled="isBusy" @click="onOpenHistoryDrawer">历史</button>
          <button type="button" class="icon-pill" :disabled="isBusy" @click="onOpenMetrics">监控</button>
          <button type="button" class="icon-pill" :disabled="isBusy" @click="onNewSession">新建</button>
        </div>
      </div>

      <template v-if="studioMode === 'cad'">
        <!-- 单行工具条：模型选择 + 模板弹出卡片，彻底释放对话区空间 -->
        <div class="left-control-row">
          <el-select
            v-if="status?.models?.length"
            v-model="selectedModelId"
            size="small"
            class="left-control-row__model"
            :disabled="isBusy"
            placeholder="选择建模模型"
          >
            <el-option
              v-for="m in status.models"
              :key="m.id"
              :label="m.configured ? m.label : `${m.label}（未配置）`"
              :value="m.id"
              :disabled="!m.configured"
            >
              <div class="model-opt">
                <span>{{ m.label }}</span>
                <span v-if="!m.configured" class="model-opt__hint">{{ m.missing_env_hint }}</span>
              </div>
            </el-option>
          </el-select>

          <div class="tpl-anchor" @click.stop>
            <button
              type="button"
              class="tpl-trigger-btn"
              :class="{ active: templatePopoverOpen }"
              :disabled="isBusy"
              @click="templatePopoverOpen = !templatePopoverOpen"
            >
              模板 ({{ templates.length }}) ▾
            </button>
            <div v-if="templatePopoverOpen" class="tpl-dropdown">
              <div class="tpl-dropdown__head">
                <span>内置参数化机械模板</span>
                <button type="button" class="tpl-dropdown__close" @click="templatePopoverOpen = false">×</button>
              </div>
              <div class="tpl-popover-grid">
                <button
                  v-for="tpl in templates"
                  :key="tpl.id"
                  type="button"
                  class="tpl-popover-card"
                  :disabled="isBusy"
                  @click="onLoadTemplate(tpl)"
                >
                  <div class="tpl-popover-card__title">{{ tpl.name }}</div>
                  <div class="tpl-popover-card__cat">{{ tpl.category }}</div>
                </button>
              </div>
            </div>
          </div>
        </div>

        <div ref="chatScrollEl" class="chat-history">
          <div
            v-for="(turn, idx) in session?.history || []"
            :key="idx"
            class="chat-bubble"
            :class="[`chat-bubble--${turn.role}`, { 'chat-bubble--error': turn.is_error }]"
          >
            <div class="chat-bubble__role">{{ turn.role === "user" ? "工程师" : "AI 建模助手" }}</div>
            <div class="chat-bubble__body">{{ formatChatContent(turn.content) }}</div>
          </div>

          <div v-if="generating" class="stream-card">
            <div class="stream-card__head">
              <div class="stream-card__title">
                <span class="stream-pulse" />
                <span>AI 建模助手</span>
              </div>
              <span class="stream-badge" :class="{ 'stream-badge--warn': streamStage === 'repair' }">
                {{ streamStageBadge }}
              </span>
            </div>
            <div class="stream-steps">
              <div
                v-for="(st, idx) in activeStreamSteps"
                :key="st.key"
                class="stream-step"
                :class="{
                  'stream-step--done': idx < streamStepIndex,
                  'stream-step--active': idx === streamStepIndex,
                }"
              >
                <span class="stream-step__dot" />
                <span>{{ st.label }}</span>
              </div>
            </div>
            <div class="stream-card__msg">{{ streamStageText || "正在生成参数化代码并在热核沙箱中编译..." }}</div>
            <div class="stream-bar"><div class="stream-bar__glow" /></div>
          </div>
        </div>

        <div v-if="pickedSurface" class="picked-banner">
          <div class="picked-banner__text">
            已点选：<strong>{{ pickedSurface.normal_label }}</strong>
            <code>({{ pickedSurface.x_mm }}, {{ pickedSurface.y_mm }}, {{ pickedSurface.z_mm }}) mm</code>
          </div>
          <div class="picked-banner__btns">
            <el-button link type="primary" size="small" @click="onInsertPickedReference">引用到对话</el-button>
            <el-button link size="small" @click="pickedSurface = null">清除</el-button>
          </div>
        </div>

        <div v-if="lastErrorDetail" class="error-persist-banner" role="alert">
          <div class="error-persist-banner__head">
            <span class="error-persist-banner__title">⚠ 上次任务失败原因（不会自动消失）</span>
            <div class="error-persist-banner__btns">
              <button type="button" class="err-mini-btn" @click="onCopyLastError">复制</button>
              <button type="button" class="err-mini-btn" @click="lastErrorDetail = ''">关闭</button>
            </div>
          </div>
          <div class="error-persist-banner__body">{{ lastErrorDetail }}</div>
        </div>

        <div
          class="chat-composer"
          :class="{ 'chat-composer--dragover': drawingDragOver }"
          @dragover="onComposerDragOver"
          @dragleave="onComposerDragLeave"
          @drop="onComposerDrop"
        >
          <input
            ref="drawingFileInputRef"
            type="file"
            accept=".png,.jpg,.jpeg,.webp,.pdf"
            multiple
            style="display: none"
            @change="onDrawingFileInputChange"
          />

          <div v-if="uploadedDrawings.length" class="drawing-strip">
            <div class="drawing-strip__head">
              <span class="drawing-strip__title">
                参考工程图（{{ uploadedDrawings.length }}/4）
                <span v-if="cachedExtractedDims" class="drawing-strip__fused">· 已识图融合</span>
              </span>
              <button type="button" class="drawing-strip__clear" @click="clearUploadedDrawings">清空</button>
            </div>
            <div class="drawing-strip__list">
              <div v-for="item in uploadedDrawings" :key="item.image_id" class="drawing-thumb">
                <img
                  :src="item.thumbnail_data_url"
                  :alt="item.filename"
                  class="drawing-thumb__img"
                  title="点击放大查看"
                  @click="openDrawingPreview(item)"
                />
                <button
                  type="button"
                  class="drawing-thumb__rm"
                  title="移除此图"
                  @click.stop="removeUploadedDrawing(item.image_id)"
                >
                  ×
                </button>
                <div class="drawing-thumb__name" :title="item.filename">{{ item.filename }}</div>
              </div>
            </div>
            <div v-if="drawingWarnings.length" class="drawing-warnings">
              <div v-for="(w, wi) in drawingWarnings.slice(0, 3)" :key="wi" class="drawing-warnings__item">
                ⚠ {{ w }}
              </div>
            </div>
          </div>

          <el-input
            v-model="promptInput"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 5 }"
            resize="none"
            class="composer-textarea"
            :disabled="isBusy"
            :placeholder="
              uploadedDrawings.length
                ? '可选：补充修改指令或直接点「✨ 识图融合」/「发送」（支持 Ctrl+V 粘贴截图）'
                : '输入零件描述或修改要求（支持拖拽或 Ctrl+V 粘贴工程图，Enter 发送）'
            "
            @keydown="onPromptKeydown"
            @paste="onComposerPaste"
          />
          <div class="composer-actions">
            <div class="composer-btn-group">
              <el-button
                size="small"
                plain
                class="composer-attach-btn"
                :loading="uploadingDrawings"
                :disabled="generating || rebuilding || refiningPrompt || uploadedDrawings.length >= 4"
                title="可选附加 2D 工程图 / 三视图 / 剖视图（PNG/JPG/WebP/PDF，最多 4 张，也支持拖拽与 Ctrl+V 粘贴）"
                @click="onTriggerDrawingPicker"
              >
                📎 附图{{ uploadedDrawings.length ? `(${uploadedDrawings.length})` : "" }}
              </el-button>
              <el-button
                v-if="lastRawPrompt"
                size="small"
                text
                :disabled="generating || rebuilding || refiningPrompt"
                @click="onRestoreRawPrompt"
              >
                还原原文
              </el-button>
              <el-button
                size="small"
                plain
                type="info"
                :loading="refiningPrompt"
                :disabled="(!promptInput.trim() && uploadedDrawings.length === 0) || generating || rebuilding || uploadingDrawings"
                :title="
                  uploadedDrawings.length
                    ? '先用视觉大模型精读工程图并与文字融合，生成可编辑的 5 段式工程提示词后再发送'
                    : '自动将大白话补全为含基准坐标系、正反面分工、防干涉约束与国标尺寸的工业级提示词'
                "
                @click="onRefinePrompt"
              >
                {{ uploadedDrawings.length ? "✨ 识图融合" : "✨ AI 润色" }}
              </el-button>
              <el-button
                type="primary"
                size="small"
                :loading="generating"
                :disabled="(!promptInput.trim() && uploadedDrawings.length === 0) || rebuilding || refiningPrompt || uploadingDrawings"
                @click="onGenerate"
              >
                发送
              </el-button>
            </div>
            <div class="composer-hint">
              build123d {{ status?.build123d_version || "" }} · 热核 · 国标 RAG · 支持拖拽/粘贴工程图
            </div>
          </div>
        </div>

        <el-dialog
          v-model="previewDrawingOpen"
          :title="previewDrawingItem ? `参考工程图：${previewDrawingItem.filename}` : '参考工程图预览'"
          width="680px"
          append-to-body
        >
          <div v-if="previewDrawingItem" class="drawing-preview-modal">
            <img :src="previewDrawingItem.thumbnail_data_url" :alt="previewDrawingItem.filename" />
            <div class="drawing-preview-modal__meta">
              分辨率：{{ previewDrawingItem.width }} × {{ previewDrawingItem.height }} px ·
              来源：{{ previewDrawingItem.source_type === "pdf_page" ? `PDF 第 ${previewDrawingItem.page_number} 页` : "图片" }}
            </div>
          </div>
        </el-dialog>
      </template>

      <!-- 外观概念 3D 模式左栏 -->
      <template v-else>
        <div class="model-selector">
          <div class="section-label">自由曲面 3D 生成引擎</div>
          <el-select
            v-model="selectedConceptProvider"
            size="small"
            style="width: 100%"
            :disabled="isBusy"
            placeholder="选择概念 3D 引擎"
          >
            <el-option
              v-for="p in conceptProviders"
              :key="p.id"
              :label="p.configured ? p.label : `${p.label}（未配置）`"
              :value="p.id"
            >
              <div class="model-opt">
                <span>{{ p.label }}</span>
                <span v-if="!p.configured" class="model-opt__hint">{{ p.missing_env_hint }}</span>
              </div>
            </el-option>
          </el-select>
        </div>

        <div class="templates-section">
          <div class="section-label">外观材质风格</div>
          <div class="template-chips">
            <button
              v-for="st in conceptStyles"
              :key="st"
              type="button"
              class="template-chip"
              :class="{ 'template-chip--active': conceptStyle === st }"
              @click="conceptStyle = st"
            >
              {{ st }}
            </button>
          </div>
        </div>

        <div class="chat-history">
          <div class="chat-empty">
            <p>
              面向<strong>异形外观、人体工学外壳、复杂自由曲面概念草模</strong>。生成带 PBR 材质的
              <code>GLB</code> 三维模型，适合工业设计评审与外观打样。
            </p>
            <p class="chat-examples-title">试试这些外观概念描述：</p>
            <ul>
              <li @click="conceptPrompt = '符合人体工学的工业手持条码扫描枪外壳，流线型防滑手柄，哑光深灰与青色点缀'">
                人体工学工业手持扫描枪外壳
              </li>
              <li @click="conceptPrompt = '带流线型散热格栅的桌面迷你工业主机铝合金外壳，圆润倒角，极简科技风'">
                流线型散热格栅桌面主机外壳
              </li>
              <li @click="conceptPrompt = '工业巡检四足机器狗流线型碳纤维机身防护罩，前部带双目摄像头窗口'">
                巡检机器狗碳纤维流线防护罩
              </li>
            </ul>
          </div>

          <div v-if="conceptJob" class="concept-status-card">
            <div class="concept-status-card__head">
              <strong>{{ conceptJob.title }}</strong>
              <span class="badge" :class="conceptJob.status === 'succeeded' ? 'badge--ok' : conceptJob.status === 'failed' ? 'badge--warn' : 'badge--info'">
                {{
                  conceptJob.status === "succeeded"
                    ? "已完成"
                    : conceptJob.status === "failed"
                      ? "失败"
                      : `生成中 ${conceptJob.progress}%`
                }}
              </span>
            </div>
            <el-progress
              v-if="conceptJob.status === 'pending' || conceptJob.status === 'running'"
              :percentage="conceptJob.progress"
              :stroke-width="6"
              style="margin-top: 8px"
            />
            <div v-if="conceptJob.error" class="concept-error">{{ conceptJob.error }}</div>
          </div>
        </div>

        <div v-if="lastErrorDetail" class="error-persist-banner" role="alert">
          <div class="error-persist-banner__head">
            <span class="error-persist-banner__title">⚠ 上次任务失败原因（不会自动消失）</span>
            <div class="error-persist-banner__btns">
              <button type="button" class="err-mini-btn" @click="onCopyLastError">复制</button>
              <button type="button" class="err-mini-btn" @click="lastErrorDetail = ''">关闭</button>
            </div>
          </div>
          <div class="error-persist-banner__body">{{ lastErrorDetail }}</div>
        </div>

        <div class="chat-composer">
          <el-input
            v-model="conceptPrompt"
            type="textarea"
            :rows="3"
            resize="none"
            :disabled="isBusy"
            placeholder="描述异形外观、曲线造型、材质质感与产品风格..."
          />
          <div class="composer-actions">
            <span class="composer-hint">输出 PBR GLB · 支持剖视与线框</span>
            <el-button
              type="primary"
              :loading="isConceptRunning"
              :disabled="!conceptPrompt.trim() || generating || rebuilding"
              @click="onGenerateConcept"
            >
              生成概念 3D
            </el-button>
          </div>
        </div>
      </template>
    </aside>

    <!-- 中栏：工作区布局控制条 + 3D 专业视口 + 可收缩指标/导出栏 -->
    <main class="t2c-pane t2c-pane--center">
      <div class="workspace-bar">
        <div class="workspace-bar__group">
          <button
            type="button"
            class="ws-btn"
            :class="{ active: !leftCollapsed }"
            title="展开或收缩左侧对话栏"
            @click="leftCollapsed = !leftCollapsed"
          >
            {{ leftCollapsed ? "展开对话 »" : "« 隐藏对话" }}
          </button>
          <span class="workspace-bar__title" :title="session?.title || '精密参数化 CAD 工作台'">
            {{ studioMode === "concept" ? (conceptJob?.title || "外观概念 3D 工作台") : (session?.title || "精密参数化 CAD 工作台") }}
          </span>
        </div>
        <div class="workspace-bar__group">
          <button
            type="button"
            class="ws-btn"
            :class="{ active: !hudCollapsed }"
            title="展开或收缩底部指标与导出工具栏"
            @click="hudCollapsed = !hudCollapsed"
          >
            {{ hudCollapsed ? "展开底部栏 ▴" : "收起底部栏 ▾" }}
          </button>
          <button
            type="button"
            class="ws-btn"
            :class="{ active: isZenMode }"
            title="一键收起或恢复左右侧栏与底部栏"
            @click="toggleZenMode"
          >
            {{ isZenMode ? "恢复面板" : "纯净视口" }}
          </button>
          <button
            type="button"
            class="ws-btn"
            :class="{ active: isFullscreen }"
            title="切换全屏沉浸模式（Esc 退出）"
            @click="toggleFullscreen"
          >
            {{ isFullscreen ? "退出全屏" : "全屏" }}
          </button>
          <button
            type="button"
            class="ws-btn"
            :class="{ active: !rightCollapsed }"
            title="展开或收缩右侧参数/DFM/代码栏"
            @click="rightCollapsed = !rightCollapsed"
          >
            {{ rightCollapsed ? "« 展开属性" : "隐藏属性 »" }}
          </button>
        </div>
      </div>

      <div class="viewport-wrap">
        <CadStudioViewer
          :mesh="studioMode === 'cad' ? session?.mesh : null"
          :glb-url="studioMode === 'concept' ? conceptJob?.glb_url : null"
          :loading="isBusy"
          @pick="onSurfacePick"
        />
      </div>

      <div v-if="!hudCollapsed && studioMode === 'concept'" class="hud-bar">
        <div class="metrics-strip">
          <div class="metric-cell">
            <span class="metric-label">生成模式</span>
            <span class="metric-val">外观概念 3D（自由曲面）</span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">当前引擎</span>
            <span class="metric-val">{{ conceptJob?.provider_label || selectedConceptProvider || "-" }}</span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">模型体积</span>
            <span class="metric-val">
              {{ conceptJob?.size_bytes ? `${(conceptJob.size_bytes / 1024).toFixed(1)} KB` : "-" }}
            </span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">生成耗时</span>
            <span class="metric-val">
              {{ conceptJob?.elapsed_ms ? `${(conceptJob.elapsed_ms / 1000).toFixed(1)} s` : "-" }}
            </span>
          </div>
        </div>
        <div class="export-strip">
          <span class="composer-hint">提示：概念 3D 为 PBR 网格模型（GLB），适用于外观评审、Blender/Rhino 深化与 3D 打印参考</span>
          <el-button type="primary" size="small" :disabled="!conceptJob?.glb_ready" @click="onDownloadConceptGlb">
            下载 GLB 模型
          </el-button>
        </div>
      </div>

      <div v-else-if="!hudCollapsed" class="hud-bar">
        <div class="metrics-strip">
          <div class="metric-cell">
            <span class="metric-label">外包尺寸 (mm)</span>
            <span class="metric-val">
              <template v-if="session?.metrics?.bbox_mm">
                {{ session.metrics.bbox_mm.x }}×{{ session.metrics.bbox_mm.y }}×{{ session.metrics.bbox_mm.z }}
              </template>
              <template v-else>-</template>
            </span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">体积 / 推荐毛坯</span>
            <span class="metric-val">
              {{ formatVolumeCm3(session?.metrics?.volume_mm3) }} cm³
              <span v-if="session?.metrics?.bbox_mm" class="metric-sub">({{ stockBlankText }})</span>
            </span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">材料估算净重</span>
            <div class="material-row">
              <select v-model="selectedMaterialId" class="material-select" aria-label="选择材料">
                <option v-for="mat in MATERIALS" :key="mat.id" :value="mat.id">
                  {{ mat.label }}
                </option>
              </select>
              <span class="metric-val">{{ estimatedWeightText }}</span>
            </div>
          </div>
          <div
            class="metric-cell metric-cell--clickable"
            @click="rightCollapsed = false; activeRightTab = 'dfm'"
          >
            <span class="metric-label">DFM 体检 / 耗时</span>
            <span
              class="metric-val"
              :class="
                session?.dfm?.status === 'pass'
                  ? 'text-ok'
                  : session?.dfm?.status === 'fail'
                    ? 'text-err'
                    : 'text-warn'
              "
            >
              <template v-if="session?.dfm">
                {{ session.dfm.score }} 分 ({{ Math.round(session.build_ms) }}ms)
              </template>
              <template v-else>-</template>
            </span>
          </div>
        </div>

        <div class="export-strip">
          <div class="export-buttons export-buttons--files">
            <span class="export-group-label">导出</span>
            <el-button size="small" :disabled="!session?.exports?.step || isBusy" @click="onDownload('step')">
              STEP
            </el-button>
            <el-button size="small" :disabled="!session?.exports?.stl || isBusy" @click="onDownload('stl')">
              STL
            </el-button>
            <el-button size="small" :disabled="!session?.exports?.step || isBusy" @click="onDownload('dxf')">
              DXF
            </el-button>
            <el-button size="small" :disabled="!session?.exports?.step || isBusy" title="预览与下载 GB/T A3 四视图工程详图" @click="onOpenDrawing">
              四视图
            </el-button>
            <el-button size="small" :disabled="!session?.exports?.py || isBusy" @click="onDownload('py')">
              .py
            </el-button>
            <el-button
              size="small"
              class="export-zip-btn"
              :disabled="!session?.exports?.step || isBusy"
              title="一键打包 STEP + STL + DXF + 四视图工程图 + .py + 工程规格与 DFM 报告"
              @click="onDownloadPackage"
            >
              交付包 ZIP
            </el-button>
          </div>
          <div class="export-buttons export-buttons--actions">
            <el-button
              size="small"
              plain
              :loading="archiving"
              :disabled="!session?.exports?.step || isBusy"
              @click="onArchive"
            >
              归档入库
            </el-button>
            <el-button
              type="primary"
              size="small"
              :loading="searchingSimilar"
              :disabled="!session?.exports?.step || isBusy"
              @click="onSearchSimilar"
            >
              零件库找相似
            </el-button>
          </div>
        </div>
      </div>
    </main>

    <!-- 右栏：参数滑块 / DFM 体检 / 代码 / 版本历史 / 相似件（可收缩） -->
    <aside v-show="!rightCollapsed" class="t2c-pane t2c-pane--right">
      <el-tabs v-model="activeRightTab" stretch class="right-tabs">
        <el-tab-pane label="参数" name="params">
          <div v-if="!session?.params_schema?.length" class="right-empty">
            暂无可调参数。生成模型或加载模板后，此处会自动显示实时参数滑块。
          </div>
          <div v-else class="params-list">
            <div class="params-header">
              <span class="section-label">拖动即刻热核重算（~0.3s）</span>
              <el-button link type="danger" size="small" :disabled="isBusy" @click="onResetParams">
                重置默认
              </el-button>
            </div>

            <div v-for="param in session.params_schema" :key="param.name" class="param-item">
              <div class="param-item__top">
                <span class="param-item__label">{{ param.label }}</span>
                <span class="param-item__meta">
                  <code>{{ param.name }}</code>
                  <span v-if="param.unit">({{ param.unit }})</span>
                </span>
              </div>

              <template v-if="param.type === 'bool'">
                <el-switch
                  v-model="(paramValues[param.name] as boolean)"
                  :disabled="isBusy"
                  @change="onParamChange"
                />
              </template>
              <template v-else>
                <div class="param-item__control">
                  <el-slider
                    v-model="(paramValues[param.name] as number)"
                    :min="param.min ?? 0"
                    :max="param.max ?? 100"
                    :step="param.step ?? 1"
                    :disabled="isBusy"
                    :show-tooltip="false"
                    @change="onParamChange"
                  />
                  <el-input-number
                    v-model="(paramValues[param.name] as number)"
                    size="small"
                    :min="param.min ?? 0"
                    :max="param.max ?? 1000"
                    :step="param.step ?? 1"
                    controls-position="right"
                    :disabled="isBusy"
                    style="width: 90px"
                    @change="onParamChange"
                  />
                </div>
              </template>
            </div>
          </div>
        </el-tab-pane>

        <el-tab-pane label="DFM" name="dfm">
          <div v-if="!session?.dfm" class="right-empty">
            生成或编译模型后，系统将自动进行 B-Rep 连通性、等效壁厚、深孔深径比与 CNC 内直角可制造性体检。
          </div>
          <div v-else class="dfm-panel">
            <div class="dfm-score-card">
              <div class="dfm-score-num" :class="`dfm-${session.dfm.status}`">{{ session.dfm.score }}</div>
              <div>
                <div class="dfm-score-title">可制造性综合评分</div>
                <div class="dfm-score-sub">
                  等效壁厚约 {{ session.dfm.est_wall_thickness_mm }} mm ·
                  拓扑 {{ session.metrics?.faces ?? 0 }} 面 / {{ session.metrics?.edges ?? 0 }} 边
                </div>
              </div>
            </div>

            <div v-for="chk in session.dfm.checks" :key="chk.code" class="dfm-item" :class="`dfm-item--${chk.level}`">
              <div class="dfm-item__title">
                <span class="dfm-dot" :class="`dfm-dot--${chk.level}`" />
                {{ chk.title }}
              </div>
              <div class="dfm-item__detail">{{ chk.detail }}</div>
            </div>

            <!-- VLM 四视图视觉审图验收卡片 -->
            <div class="vlm-card">
              <div class="vlm-card__head">
                <div>
                  <div class="vlm-card__title">VLM 四视图视觉审图</div>
                  <div class="vlm-card__model">
                    {{ session.visual_audit?.model || status?.vlm_model || "未配置视觉模型" }}
                  </div>
                </div>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="auditingVisual"
                  :disabled="!session || isBusy || !status?.vlm_visual_critic"
                  @click="onRunVisualAudit"
                >
                  {{ session.visual_audit?.score != null ? "重新审图" : "立即审图" }}
                </el-button>
              </div>

              <div v-if="session.visual_audit" class="vlm-card__body">
                <div class="vlm-card__score-row">
                  <span
                    class="badge"
                    :class="session.visual_audit.approved ? 'badge--ok' : 'badge--warn'"
                  >
                    {{
                      session.visual_audit.score != null
                        ? `${session.visual_audit.score} 分 · ${session.visual_audit.approved ? "验收通过" : "建议修正"}`
                        : "已跳过/降级"
                    }}
                  </span>
                </div>
                <div class="vlm-card__summary">{{ session.visual_audit.summary }}</div>
                <ul v-if="session.visual_audit.issues?.length" class="vlm-card__issues">
                  <li v-for="(iss, i) in session.visual_audit.issues" :key="i">{{ iss }}</li>
                </ul>
                <div v-if="session.visual_audit.enabled" class="vlm-card__img-wrap">
                  <img
                    v-if="!inspectionImgFailed"
                    :src="getInspectionPngUrl(session.session_id, inspectionImgTs)"
                    alt="四视图审图投影"
                    class="vlm-card__img"
                    title="点击放大查看四视图审图原图"
                    @click="inspectionModalOpen = true"
                    @error="inspectionImgFailed = true"
                  />
                  <div v-else class="vlm-card__img-fallback">
                    <span>四视图图片加载失败</span>
                    <el-button link type="primary" size="small" @click="inspectionImgFailed = false; inspectionImgTs = Date.now()">
                      重试加载
                    </el-button>
                  </div>
                  <div v-if="!inspectionImgFailed" class="vlm-card__img-actions">
                    <el-button link type="primary" size="small" @click="inspectionModalOpen = true">查看大图</el-button>
                  </div>
                </div>
              </div>
              <div v-else class="vlm-card__empty">
                {{
                  status?.vlm_visual_critic
                    ? "对话生成模型时会自动执行；点击右上角「立即审图」可随时对当前模型进行四视图看图验收。"
                    : "当前环境未开启 VLM（配置 GEMINI_API_KEY 或国内 DASHSCOPE_API_KEY 后启用）。"
                }}
              </div>
            </div>
          </div>
        </el-tab-pane>

        <el-tab-pane label="代码" name="code">
          <div class="code-panel">
            <div class="code-toolbar">
              <span class="section-label">build123d Python（可编辑）</span>
              <el-button
                type="primary"
                size="small"
                :loading="rebuilding"
                :disabled="!session || !codeDraft.trim() || generating"
                @click="onRunCode"
              >
                运行代码
              </el-button>
            </div>
            <el-alert
              v-if="session?.error"
              type="error"
              :title="session.error"
              :closable="false"
              show-icon
              style="margin-bottom: 8px"
            />
            <textarea
              v-model="codeDraft"
              class="code-editor"
              spellcheck="false"
              placeholder="生成模型后，完整的参数化 build123d 代码将显示在此处..."
            />
          </div>
        </el-tab-pane>

        <el-tab-pane :label="session?.versions?.length ? `版本(${session.versions.length})` : '版本'" name="versions">
          <div v-if="!session?.versions?.length" class="right-empty">
            每次对话生成或手工改代码编译后会自动保存版本快照，支持随时一键回退。
          </div>
          <div v-else class="versions-list">
            <div
              v-for="ver in [...(session.versions || [])].reverse()"
              :key="ver.version"
              class="version-card"
              :class="{ 'version-card--current': ver.version === session.current_version }"
            >
              <div class="version-card__head">
                <span class="version-badge">v{{ ver.version }}</span>
                <span class="version-time">{{ formatTime(ver.timestamp) }}</span>
                <el-button
                  v-if="ver.version !== session.current_version"
                  link
                  type="primary"
                  size="small"
                  :disabled="isBusy"
                  @click="onRevertVersion(ver.version)"
                >
                  回退此版本
                </el-button>
                <span v-else class="version-current-tag">当前</span>
              </div>
              <div class="version-card__note">{{ ver.note }}</div>
              <div class="version-card__meta">
                <span v-if="ver.bbox_mm?.x">
                  {{ ver.bbox_mm.x }}×{{ ver.bbox_mm.y }}×{{ ver.bbox_mm.z }} mm
                </span>
                <span v-if="ver.dfm_score != null">DFM {{ ver.dfm_score }}分</span>
              </div>
            </div>
          </div>
        </el-tab-pane>

        <el-tab-pane :label="similarHits.length ? `相似(${similarHits.length})` : '相似'" name="similar">
          <div v-if="searchingSimilar" class="right-empty">正在用生成的 STEP 模型检索企业零件库...</div>
          <div v-else-if="!similarHits.length" class="right-empty">
            点击视口下方的「零件库找相似」，即可直接拿当前生成的 STEP 模型在 3,000+ 历史零件库中查重。
          </div>
          <div v-else class="similar-list">
            <div v-if="similarSummary" class="similar-summary">{{ similarSummary }}</div>
            <div v-for="hit in similarHits" :key="hit.part_id" class="similar-card">
              <div class="similar-card__head">
                <span class="similar-card__rank">#{{ hit.rank }}</span>
                <span class="similar-card__id">{{ hit.part_id }}</span>
                <span class="similar-card__score">{{ (hit.score * 100).toFixed(1) }}%</span>
              </div>
              <div class="similar-card__meta">
                <span>族：{{ hit.part_family }}</span>
                <span v-if="hit.bounding_box?.length">
                  {{ Math.round(hit.bounding_box.length) }}×{{ Math.round(hit.bounding_box.width) }}×{{ Math.round(hit.bounding_box.height) }} mm
                </span>
              </div>
              <div v-if="hit.reasons?.length" class="similar-card__reasons">
                {{ hit.reasons.slice(0, 3).join(" · ") }}
              </div>
            </div>
          </div>
        </el-tab-pane>
      </el-tabs>
    </aside>

    <!-- 四视图工程图弹窗（Pillar 4） -->
    <el-dialog v-model="drawingModalOpen" title="自动四视图工程图（主 / 左 / 俯 / 等轴测）" width="84%" top="4vh">
      <div class="drawing-preview-wrap">
        <img v-if="drawingUrl" :src="drawingUrl" alt="四视图工程图" class="drawing-preview-img" />
      </div>
      <template #footer>
        <el-button @click="drawingModalOpen = false">关闭</el-button>
        <el-button type="primary" @click="onDownload('svg')">下载 SVG 工程图</el-button>
      </template>
    </el-dialog>

    <!-- VLM 四视图视觉审图原图放大弹窗 -->
    <el-dialog v-model="inspectionModalOpen" title="VLM 四视图视觉审图原图（正 / 左 / 俯 / 等轴测）" width="82%" top="4vh">
      <div class="drawing-preview-wrap">
        <img
          v-if="session && inspectionModalOpen"
          :src="getInspectionPngUrl(session.session_id, inspectionImgTs)"
          alt="VLM 四视图审图原图"
          class="drawing-preview-img"
        />
      </div>
      <template #footer>
        <el-button @click="inspectionModalOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 历史会话抽屉（Pillar 5 + 双引擎历史） -->
    <el-drawer v-model="historyDrawerOpen" title="历史建模记录" size="400px">
      <el-tabs v-model="historyTab" stretch>
        <el-tab-pane :label="`精密 CAD (${savedSessions.length})`" name="cad">
          <div v-if="loadingHistory" class="right-empty">正在加载历史记录...</div>
          <div v-else-if="!savedSessions.length" class="right-empty">暂无精密 CAD 建模会话。</div>
          <div v-else class="history-list">
            <div v-for="item in savedSessions" :key="item.session_id" class="history-item">
              <div class="history-item__main" @click="studioMode = 'cad'; onSelectHistorySession(item)">
                <div class="history-item__title">{{ item.title }}</div>
                <div class="history-item__meta">
                  <span v-if="item.bbox_mm">{{ item.bbox_mm.x }}×{{ item.bbox_mm.y }}×{{ item.bbox_mm.z }} mm</span>
                  <span v-if="item.dfm_score != null">DFM {{ item.dfm_score }}</span>
                  <span>{{ item.version_count }} 版</span>
                  <span>{{ formatTime(item.updated_at) }}</span>
                </div>
              </div>
              <el-button link type="danger" size="small" @click="onDeleteHistorySession(item)">删除</el-button>
            </div>
          </div>
        </el-tab-pane>
        <el-tab-pane :label="`外观概念 3D (${savedConceptJobs.length})`" name="concept">
          <div v-if="loadingHistory" class="right-empty">正在加载历史记录...</div>
          <div v-else-if="!savedConceptJobs.length" class="right-empty">暂无外观概念 3D 生成记录。</div>
          <div v-else class="history-list">
            <div v-for="job in savedConceptJobs" :key="job.job_id" class="history-item">
              <div class="history-item__main" @click="onSelectHistoryConcept(job)">
                <div class="history-item__title">{{ job.title }}</div>
                <div class="history-item__meta">
                  <span>{{ job.provider }}</span>
                  <span>{{ job.status }}</span>
                  <span>{{ formatTime(job.updated_at) }}</span>
                </div>
              </div>
              <el-button link type="danger" size="small" @click="onDeleteHistoryConcept(job)">删除</el-button>
            </div>
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-drawer>

    <!-- 企业级运行监控与治理弹窗 -->
    <el-dialog v-model="metricsModalOpen" title="Text-to-CAD 企业级运行监控（近 30 天）" width="600px">
      <div v-if="loadingMetrics" class="right-empty">正在聚合审计指标...</div>
      <div v-else-if="enterpriseMetrics" class="metrics-modal">
        <div class="metrics-kpi-grid">
          <div class="kpi-box">
            <div class="kpi-label">总生成次数</div>
            <div class="kpi-val">{{ enterpriseMetrics.generations.total }}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">综合成功率</div>
            <div class="kpi-val text-ok">
              {{ enterpriseMetrics.generations.success_rate_pct ?? "-" }}{{ enterpriseMetrics.generations.success_rate_pct != null ? "%" : "" }}
            </div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">平均热核编译</div>
            <div class="kpi-val">
              {{ enterpriseMetrics.latency_ms.avg_build_ms ?? "-" }}{{ enterpriseMetrics.latency_ms.avg_build_ms != null ? " ms" : "" }}
            </div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">Token 总消耗</div>
            <div class="kpi-val">{{ enterpriseMetrics.tokens.total.toLocaleString() }}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">调参重算 / 归档</div>
            <div class="kpi-val">{{ enterpriseMetrics.rebuilds }} / {{ enterpriseMetrics.archives }}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">磁盘占用 / 会话数</div>
            <div class="kpi-val">{{ enterpriseMetrics.storage.disk_usage_mb }} MB ({{ enterpriseMetrics.storage.session_count }})</div>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button plain @click="onCleanupSessions">清理过期会话</el-button>
        <el-button type="primary" @click="metricsModalOpen = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.t2c-studio {
  /* Modern Industrial Dark UI (Onshape / Fusion 360 / Linear / Blender 质感) */
  --t2c-bg: #0f1216;
  --t2c-surface: rgba(23, 27, 33, 0.86);
  --t2c-surface-elevated: rgba(31, 37, 45, 0.9);
  --t2c-surface-inset: rgba(15, 18, 23, 0.78);
  --t2c-border: rgba(255, 255, 255, 0.085);
  --t2c-border-highlight: rgba(255, 255, 255, 0.14);
  --t2c-accent: #38bdf8;
  --t2c-accent-bg: rgba(56, 189, 248, 0.16);
  --t2c-ok: #22c55e;
  --t2c-warn: #f59e0b;
  --t2c-danger: #ef4444;
  --t2c-text: #e6ebf1;
  --t2c-text-muted: #8b95a5;

  display: grid;
  grid-template-columns: minmax(310px, 355px) minmax(440px, 1fr) minmax(310px, 345px);
  gap: 10px;
  height: 100%;
  min-height: 0;
  background: var(--t2c-bg);
  padding: 6px;
  border-radius: 12px;
  box-sizing: border-box;
  overflow: hidden;
}

.t2c-studio--fullscreen {
  position: fixed;
  inset: 0;
  z-index: 1500;
  width: 100vw;
  height: 100vh !important;
  min-height: 100vh;
  padding: 10px;
  border-radius: 0;
  background: var(--t2c-bg);
  box-sizing: border-box;
}

.workspace-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 8px;
  padding: 2px 2px 7px;
  border-bottom: 1px solid var(--t2c-border);
  flex-shrink: 0;
  min-width: 0;
}

.workspace-bar__group {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 5px;
  min-width: 0;
}

.workspace-bar__group:first-child {
  flex: 1 1 0;
  overflow: hidden;
}

.workspace-bar__group:last-child {
  flex-shrink: 0;
}

.workspace-bar__title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--t2c-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1 1 auto;
  min-width: 0;
}

.ws-btn {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid var(--t2c-border);
  color: var(--t2c-text-muted);
  font-size: 11.5px;
  padding: 3px 7px;
  border-radius: 6px;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.ws-btn:hover {
  border-color: rgba(56, 189, 248, 0.45);
  color: var(--t2c-accent);
  background: rgba(56, 189, 248, 0.08);
}

.ws-btn.active {
  background: var(--t2c-accent-bg);
  border-color: rgba(56, 189, 248, 0.48);
  color: #f0f9ff;
}

@media (max-width: 1220px) {
  .t2c-studio {
    grid-template-columns: 1fr !important;
    height: auto;
  }
}

.t2c-pane {
  background: var(--t2c-surface);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid var(--t2c-border);
  border-radius: 10px;
  box-shadow:
    0 10px 30px rgba(0, 0, 0, 0.36),
    inset 0 1px 0 rgba(255, 255, 255, 0.06);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 0;
}

.t2c-pane--left {
  padding: 12px 14px;
  gap: 8px;
  overflow: hidden;
  min-height: 0;
  max-height: 100%;
  position: relative;
  z-index: 20;
}

.left-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--t2c-border);
  flex-shrink: 0;
}

.left-control-row {
  display: flex;
  align-items: center;
  gap: 8px;
  position: relative;
  flex-shrink: 0;
}

.left-control-row__model {
  flex: 1;
  min-width: 0;
}

.tpl-anchor {
  position: relative;
  flex-shrink: 0;
}

.tpl-trigger-btn {
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid var(--t2c-border-highlight);
  color: var(--t2c-text);
  font-size: 12px;
  font-weight: 500;
  padding: 4px 10px;
  height: 28px;
  border-radius: 6px;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.tpl-trigger-btn:hover:not(:disabled),
.tpl-trigger-btn.active {
  border-color: rgba(56, 189, 248, 0.55);
  background: var(--t2c-accent-bg);
  color: #f0f9ff;
}

.tpl-trigger-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tpl-dropdown {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  width: min(324px, calc(100vw - 48px));
  max-width: 340px;
  z-index: 120;
  background: rgba(24, 29, 36, 0.96);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border: 1px solid var(--t2c-border-highlight);
  border-radius: 10px;
  padding: 10px;
  box-shadow:
    0 18px 42px rgba(0, 0, 0, 0.55),
    inset 0 1px 0 rgba(255, 255, 255, 0.08);
}

.tpl-dropdown__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: var(--t2c-text-muted);
  margin-bottom: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--t2c-border);
}

.tpl-dropdown__close {
  background: transparent;
  border: none;
  color: var(--t2c-text-muted);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  padding: 0 4px;
}

.tpl-dropdown__close:hover {
  color: var(--t2c-text);
}

.icon-pill {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid var(--t2c-border);
  color: var(--t2c-text-muted);
  font-size: 11.5px;
  padding: 4px 8px;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.icon-pill:hover:not(:disabled) {
  border-color: rgba(56, 189, 248, 0.48);
  color: var(--t2c-accent);
  background: rgba(56, 189, 248, 0.08);
}

.icon-pill:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tpl-popover-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.tpl-popover-card {
  background: rgba(255, 255, 255, 0.035);
  border: 1px solid var(--t2c-border);
  border-radius: 7px;
  padding: 8px 10px;
  text-align: left;
  cursor: pointer;
  transition: all 0.15s ease;
}

.tpl-popover-card:hover:not(:disabled) {
  border-color: rgba(56, 189, 248, 0.52);
  background: var(--t2c-accent-bg);
}

.tpl-popover-card__title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--t2c-text);
}

.tpl-popover-card__cat {
  font-size: 11px;
  color: var(--t2c-text-muted);
  margin-top: 2px;
}

.chat-empty__hero {
  font-size: 14px;
  font-weight: 600;
  color: var(--t2c-text);
  margin-bottom: 6px;
}

.chat-bubble--streaming {
  border-color: rgba(56, 189, 248, 0.48);
  background: rgba(56, 189, 248, 0.1);
}

.stream-card {
  position: relative;
  flex-shrink: 0;
  overflow: hidden;
  border-radius: 10px;
  padding: 11px 12px 13px;
  background: linear-gradient(145deg, rgba(28, 34, 43, 0.94), rgba(20, 25, 32, 0.96));
  border: 1px solid rgba(56, 189, 248, 0.38);
  box-shadow:
    0 8px 22px rgba(0, 0, 0, 0.32),
    inset 0 1px 0 rgba(255, 255, 255, 0.08);
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.stream-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.stream-card__title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 600;
  color: var(--t2c-text);
}

.stream-pulse {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #38bdf8;
  box-shadow: 0 0 0 0 rgba(56, 189, 248, 0.65);
  animation: t2c-pulse 1.6s infinite;
}

@keyframes t2c-pulse {
  0% {
    box-shadow: 0 0 0 0 rgba(56, 189, 248, 0.65);
  }
  70% {
    box-shadow: 0 0 0 7px rgba(56, 189, 248, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(56, 189, 248, 0);
  }
}

.stream-badge {
  font-size: 11px;
  font-weight: 600;
  color: #7dd3fc;
  background: rgba(56, 189, 248, 0.14);
  border: 1px solid rgba(56, 189, 248, 0.35);
  padding: 2px 7px;
  border-radius: 999px;
}

.stream-badge--warn {
  color: #fcd34d;
  background: rgba(245, 158, 11, 0.14);
  border-color: rgba(245, 158, 11, 0.4);
}

.stream-steps {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 10px;
}

.stream-step {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 10.5px;
  color: var(--t2c-text-muted);
  opacity: 0.6;
  white-space: nowrap;
}

.stream-step__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #475569;
  flex-shrink: 0;
}

.stream-step--done {
  color: #4ade80;
  opacity: 0.95;
}

.stream-step--done .stream-step__dot {
  background: #22c55e;
}

.stream-step--active {
  color: #e0f2fe;
  font-weight: 600;
  opacity: 1;
}

.stream-step--active .stream-step__dot {
  background: #38bdf8;
  box-shadow: 0 0 6px #38bdf8;
}

.stream-card__msg {
  font-size: 12px;
  color: #cbd5e1;
  line-height: 1.5;
  font-family: "JetBrains Mono", Consolas, "Microsoft YaHei", sans-serif;
}

.stream-bar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2.5px;
  background: rgba(255, 255, 255, 0.06);
  overflow: hidden;
}

.stream-bar__glow {
  width: 42%;
  height: 100%;
  background: linear-gradient(90deg, transparent, #38bdf8, #7dd3fc, transparent);
  animation: t2c-shimmer 1.5s ease-in-out infinite;
}

@keyframes t2c-shimmer {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(260%);
  }
}

.t2c-pane--center {
  padding: 10px;
  gap: 10px;
}

.t2c-pane--right {
  padding: 6px 12px 12px;
}

/* 统一深色工业风细滚动条 */
.chat-history::-webkit-scrollbar,
.right-tabs :deep(.el-tabs__content)::-webkit-scrollbar,
.code-editor::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}

.chat-history::-webkit-scrollbar-thumb,
.right-tabs :deep(.el-tabs__content)::-webkit-scrollbar-thumb,
.code-editor::-webkit-scrollbar-thumb {
  background: rgba(66, 215, 255, 0.22);
  border-radius: 4px;
}

.chat-history::-webkit-scrollbar-thumb:hover,
.right-tabs :deep(.el-tabs__content)::-webkit-scrollbar-thumb:hover,
.code-editor::-webkit-scrollbar-thumb:hover {
  background: rgba(66, 215, 255, 0.42);
}

.templates-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  cursor: pointer;
  user-select: none;
}

.toggle-link {
  font-size: 11px;
  color: var(--ind-link);
}

.toggle-link:hover {
  text-decoration: underline;
}

.pane-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.header-actions {
  display: flex;
  gap: 6px;
}

.pane-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ind-text);
}

.pane-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}

.badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  font-family: "JetBrains Mono", Consolas, monospace;
}

.badge--ok {
  background: rgba(34, 197, 94, 0.16);
  color: #6ee7b7;
  border: 1px solid rgba(34, 197, 94, 0.35);
}

.badge--info {
  background: rgba(15, 164, 212, 0.18);
  color: var(--ind-accent-bright);
  border: 1px solid rgba(66, 215, 255, 0.35);
}

.badge--warn {
  background: rgba(245, 158, 11, 0.16);
  color: #fcd34d;
  border: 1px solid rgba(245, 158, 11, 0.35);
}

.section-label {
  font-size: 12px;
  color: var(--ind-text-secondary);
  font-weight: 500;
}

.templates-section,
.model-selector {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.model-opt {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.model-opt__hint {
  font-size: 11px;
  color: var(--ind-text-placeholder);
}

.template-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.template-chip {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--ind-border);
  color: var(--ind-text-regular);
  font-size: 12px;
  padding: 4px 9px;
  border-radius: 5px;
  cursor: pointer;
  transition: all 0.15s;
}

.template-chip:hover:not(:disabled) {
  border-color: var(--ind-accent-bright);
  color: var(--ind-accent-bright);
}

.template-chip--active {
  border-color: var(--ind-accent-bright);
  background: rgba(15, 164, 212, 0.25);
  color: #eaf8ff;
}

.mode-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 3px;
  background: var(--t2c-surface-inset);
  padding: 3px;
  border-radius: 7px;
  border: 1px solid var(--t2c-border);
}

.mode-switch__btn {
  background: transparent;
  border: none;
  color: var(--t2c-text-muted);
  font-size: 12px;
  font-weight: 500;
  padding: 5px 8px;
  border-radius: 5px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.mode-switch__btn.active {
  background: var(--t2c-accent-bg);
  color: #f0f9ff;
  box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.45);
}

.concept-status-card {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--ind-border);
  border-radius: 6px;
  padding: 10px;
  font-size: 12px;
}

.concept-status-card__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.concept-error {
  margin-top: 6px;
  color: #fca5a5;
  font-size: 11.5px;
  line-height: 1.45;
}

.template-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.chat-history {
  flex: 1 1 0;
  min-height: 90px;
  overflow-y: auto;
  overflow-x: hidden;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 2px 4px 4px 0;
}

.chat-empty {
  font-size: 13px;
  color: var(--ind-text-secondary);
  line-height: 1.65;
  padding: 6px 2px;
}

.chat-examples-title {
  margin-top: 12px;
  margin-bottom: 6px;
  color: var(--ind-text-regular);
  font-weight: 500;
}

.chat-empty ul {
  padding-left: 16px;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.chat-empty li {
  cursor: pointer;
  color: var(--ind-link);
}

.chat-empty li:hover {
  text-decoration: underline;
}

.chat-bubble {
  flex-shrink: 0;
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.chat-bubble--user {
  background: rgba(56, 189, 248, 0.1);
  border: 1px solid rgba(56, 189, 248, 0.24);
  border-left: 3px solid #38bdf8;
}

.chat-bubble--assistant {
  background: var(--t2c-surface-elevated);
  border: 1px solid var(--t2c-border);
}

.chat-bubble--error {
  border-color: rgba(239, 68, 68, 0.5);
  background: rgba(239, 68, 68, 0.14);
}

.chat-bubble__role {
  font-size: 11px;
  color: var(--ind-text-secondary);
  margin-bottom: 3px;
  font-weight: 600;
}

.picked-banner {
  background: rgba(250, 204, 21, 0.12);
  border: 1px solid rgba(250, 204, 21, 0.4);
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 11.5px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex-shrink: 0;
}

.picked-banner__text {
  color: var(--ind-text);
}

.picked-banner__btns {
  display: flex;
  gap: 10px;
}

.chat-composer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
  transition: border-color 0.15s ease, background-color 0.15s ease;
  flex-shrink: 0;
  min-width: 0;
}

.composer-textarea :deep(.el-textarea__inner) {
  max-height: 120px;
  overflow-y: auto;
  line-height: 1.48;
  font-size: 12.5px;
}

.chat-composer--dragover {
  border-color: #38bdf8;
  background: rgba(56, 189, 248, 0.08);
  border-radius: 6px;
}

.drawing-strip {
  background: rgba(15, 23, 42, 0.55);
  border: 1px solid rgba(56, 189, 248, 0.28);
  border-radius: 6px;
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.drawing-strip__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11px;
  color: var(--ind-text-secondary);
}

.drawing-strip__fused {
  color: #34d399;
  font-weight: 600;
}

.drawing-strip__clear {
  background: transparent;
  border: none;
  color: #94a3b8;
  font-size: 11px;
  cursor: pointer;
  padding: 0 4px;
}

.drawing-strip__clear:hover {
  color: #f87171;
}

.drawing-strip__list {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.drawing-thumb {
  position: relative;
  width: 62px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.drawing-thumb__img {
  width: 62px;
  height: 46px;
  object-fit: cover;
  border-radius: 4px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: #ffffff;
  cursor: zoom-in;
}

.drawing-thumb__rm {
  position: absolute;
  top: -5px;
  right: -5px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: none;
  background: rgba(15, 23, 42, 0.88);
  color: #f8fafc;
  font-size: 11px;
  line-height: 16px;
  text-align: center;
  cursor: pointer;
  padding: 0;
}

.drawing-thumb__rm:hover {
  background: #ef4444;
}

.drawing-thumb__name {
  font-size: 10px;
  color: var(--ind-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.drawing-warnings {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 2px;
  border-top: 1px dashed rgba(251, 191, 36, 0.25);
  max-height: 54px;
  overflow-y: auto;
}

.drawing-warnings__item {
  font-size: 11px;
  color: #fbbf24;
  line-height: 1.4;
}

.drawing-preview-modal {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.drawing-preview-modal img {
  max-width: 100%;
  max-height: 65vh;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.3);
  background: #ffffff;
}

.drawing-preview-modal__meta {
  font-size: 12px;
  color: var(--ind-text-secondary);
}

.composer-actions {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.error-persist-banner {
  background: rgba(239, 68, 68, 0.12);
  border: 1px solid rgba(248, 113, 113, 0.48);
  border-radius: 7px;
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex-shrink: 0;
}

.error-persist-banner__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.error-persist-banner__title {
  font-size: 11.5px;
  font-weight: 600;
  color: #fca5a5;
}

.error-persist-banner__btns {
  display: flex;
  gap: 6px;
}

.err-mini-btn {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(248, 113, 113, 0.35);
  color: #fecaca;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  cursor: pointer;
}

.err-mini-btn:hover {
  background: rgba(248, 113, 113, 0.22);
}

.error-persist-banner__body {
  font-size: 11.5px;
  line-height: 1.45;
  color: #fee2e2;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 78px;
  overflow-y: auto;
  user-select: text;
}

.composer-btn-group {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
  width: 100%;
  min-width: 0;
}

.composer-btn-group :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

.composer-btn-group :deep(.el-button--small) {
  padding: 5px 9px;
  height: 26px;
  font-size: 12px;
}

.composer-btn-group :deep(.el-button--info.is-plain) {
  background: rgba(56, 189, 248, 0.1);
  border-color: rgba(56, 189, 248, 0.36);
  color: #bae6fd;
}

.composer-btn-group :deep(.el-button--info.is-plain:hover:not(.is-disabled)) {
  background: rgba(56, 189, 248, 0.2);
  border-color: rgba(56, 189, 248, 0.6);
  color: #f0f9ff;
}

.composer-btn-group :deep(.el-button.is-disabled) {
  opacity: 0.45 !important;
  filter: grayscale(0.25);
}

.composer-btn-group :deep(.el-button--primary.is-disabled) {
  background: rgba(56, 189, 248, 0.14) !important;
  border-color: rgba(56, 189, 248, 0.24) !important;
  color: rgba(226, 232, 240, 0.5) !important;
  opacity: 1 !important;
  filter: none;
}

.composer-attach-btn {
  margin-right: auto;
}

.composer-hint {
  font-size: 11px;
  color: #8b9bb0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.viewport-wrap {
  flex: 1;
  min-height: 0;
}

.hud-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: rgba(20, 24, 30, 0.88);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border: 1px solid var(--t2c-border);
  border-radius: 8px;
  padding: 10px 12px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05);
}

.metrics-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.metric-cell {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 3px;
  background: var(--t2c-surface-inset);
  border: 1px solid var(--t2c-border);
  border-radius: 6px;
  padding: 6px 10px;
  min-width: fit-content;
}

.metric-cell--clickable {
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.metric-cell--clickable:hover {
  border-color: rgba(56, 189, 248, 0.45);
}

.metric-label {
  font-size: 11px;
  color: var(--ind-text-secondary);
  white-space: nowrap;
}

.metric-val {
  font-size: 12.5px;
  font-family: "JetBrains Mono", Consolas, monospace;
  font-variant-numeric: tabular-nums;
  color: var(--ind-text);
  font-weight: 500;
  white-space: nowrap;
  overflow: visible;
  text-overflow: clip;
  flex-shrink: 0;
}

.metric-sub {
  font-size: 11px;
  color: var(--ind-text-secondary);
}

.material-row {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  min-width: max-content;
}

.material-select {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--t2c-border-highlight);
  color: var(--t2c-text);
  font-size: 11.5px;
  padding: 2px 5px;
  height: 24px;
  border-radius: 5px;
  outline: none;
  cursor: pointer;
  width: auto;
}

.material-select:hover,
.material-select:focus {
  border-color: rgba(56, 189, 248, 0.55);
}

.material-select option {
  background: #171b21;
  color: #e6ebf1;
}

.text-ok {
  color: #6ee7b7;
}

.text-warn {
  color: #fcd34d;
}

.text-err {
  color: #f87171;
}

.export-strip {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding-top: 8px;
  border-top: 1px solid var(--t2c-border);
}

.export-buttons {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.export-buttons :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

.export-buttons :deep(.el-button--small) {
  height: 26px;
  padding: 0 9px;
  font-size: 11.5px;
}

.export-buttons--actions {
  margin-left: auto;
}

.export-group-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--t2c-text-muted);
  letter-spacing: 0.04em;
  padding-right: 2px;
  white-space: nowrap;
}

.export-zip-btn {
  background: rgba(16, 185, 129, 0.14) !important;
  border-color: rgba(16, 185, 129, 0.42) !important;
  color: #6ee7b7 !important;
}

.export-zip-btn:hover:not(.is-disabled) {
  background: rgba(16, 185, 129, 0.24) !important;
  border-color: rgba(16, 185, 129, 0.65) !important;
  color: #a7f3d0 !important;
}

.export-zip-btn.is-disabled {
  opacity: 0.4 !important;
}

.right-tabs {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.right-tabs :deep(.el-tabs__header) {
  margin-bottom: 10px;
}

.right-tabs :deep(.el-tabs__item) {
  padding: 0 6px !important;
  font-size: 12px;
  height: 36px;
  line-height: 36px;
}

.right-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.right-tabs :deep(.el-tab-pane) {
  height: 100%;
}

.right-empty {
  font-size: 13px;
  color: var(--ind-text-secondary);
  line-height: 1.6;
  padding: 16px 4px;
}

.params-list,
.dfm-panel,
.versions-list,
.similar-list,
.history-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.params-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.param-item {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 8px 10px;
}

.param-item__top {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 4px;
}

.param-item__label {
  font-size: 13px;
  color: var(--ind-text);
  font-weight: 500;
}

.param-item__meta {
  font-size: 11px;
  color: var(--ind-text-secondary);
}

.param-item__control {
  display: flex;
  align-items: center;
  gap: 12px;
}

.param-item__control :deep(.el-slider) {
  flex: 1;
}

.dfm-score-card {
  display: flex;
  align-items: center;
  gap: 14px;
  background: var(--ind-bg-elevated);
  border: 1px solid var(--ind-border);
  border-radius: 8px;
  padding: 12px;
}

.dfm-score-num {
  font-size: 28px;
  font-weight: 700;
  font-family: "JetBrains Mono", Consolas, monospace;
  min-width: 48px;
  text-align: center;
}

.dfm-pass {
  color: #6ee7b7;
}
.dfm-warn {
  color: #fcd34d;
}
.dfm-fail {
  color: #f87171;
}

.dfm-score-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ind-text);
}

.dfm-score-sub {
  font-size: 11.5px;
  color: var(--ind-text-secondary);
  margin-top: 2px;
}

.dfm-item {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-left: 3px solid transparent;
  border-radius: 6px;
  padding: 8px 10px;
}

.dfm-item--pass {
  border-left-color: #22c55e;
}
.dfm-item--warn {
  border-left-color: #f59e0b;
}
.dfm-item--fail {
  border-left-color: #ef4444;
}

.dfm-item__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ind-text);
}

.dfm-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.dfm-dot--pass {
  background: #22c55e;
}
.dfm-dot--warn {
  background: #f59e0b;
}
.dfm-dot--fail {
  background: #ef4444;
}

.dfm-item__detail {
  font-size: 11.5px;
  color: var(--ind-text-secondary);
  margin-top: 4px;
  line-height: 1.45;
}

.vlm-card {
  background: var(--t2c-surface-elevated);
  border: 1px solid var(--t2c-border-highlight);
  border-radius: 8px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vlm-card__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.vlm-card__title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--t2c-text);
}

.vlm-card__model {
  font-size: 11px;
  color: var(--t2c-accent);
  font-family: "JetBrains Mono", Consolas, monospace;
}

.vlm-card__body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vlm-card__summary,
.vlm-card__empty {
  font-size: 12px;
  color: var(--t2c-text-muted);
  line-height: 1.5;
}

.vlm-card__issues {
  margin: 0;
  padding-left: 16px;
  font-size: 11.5px;
  color: #fca5a5;
  line-height: 1.45;
}

.vlm-card__img-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.vlm-card__img {
  width: 100%;
  border-radius: 6px;
  border: 1px solid var(--t2c-border);
  background: #ffffff;
  margin-top: 2px;
  cursor: zoom-in;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.vlm-card__img:hover {
  border-color: rgba(56, 189, 248, 0.65);
}

.vlm-card__img-actions {
  display: flex;
  justify-content: flex-end;
}

.vlm-card__img-fallback {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px dashed var(--t2c-border-highlight);
  font-size: 11.5px;
  color: var(--t2c-text-muted);
}

.vlm-card :deep(.el-button.is-disabled) {
  background: rgba(255, 255, 255, 0.03) !important;
  border-color: rgba(148, 163, 184, 0.2) !important;
  color: rgba(148, 163, 184, 0.45) !important;
}

.code-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  gap: 8px;
  min-width: 0;
}

.code-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.code-editor {
  flex: 1;
  min-height: 360px;
  width: 100%;
  box-sizing: border-box;
  background: #0d1015;
  color: #dce6f2;
  border: 1px solid var(--t2c-border);
  border-radius: 6px;
  padding: 10px;
  font-family: "JetBrains Mono", Consolas, monospace;
  font-size: 12px;
  line-height: 1.55;
  resize: none;
  outline: none;
}

.code-editor:focus {
  border-color: rgba(56, 189, 248, 0.55);
}

.version-card {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.version-card--current {
  border-color: var(--ind-accent);
}

.version-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.version-badge {
  font-family: "JetBrains Mono", Consolas, monospace;
  font-size: 12px;
  font-weight: 700;
  color: var(--ind-accent-bright);
}

.version-time {
  flex: 1;
  font-size: 11px;
  color: var(--ind-text-secondary);
}

.version-current-tag {
  font-size: 11px;
  color: #6ee7b7;
}

.version-card__note {
  font-size: 12.5px;
  color: var(--ind-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-card__meta {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: var(--ind-text-secondary);
  font-family: "JetBrains Mono", Consolas, monospace;
}

.similar-summary {
  font-size: 12px;
  color: var(--ind-text-secondary);
  background: var(--ind-bg-elevated);
  padding: 8px;
  border-radius: 6px;
  line-height: 1.5;
}

.similar-card {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.similar-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-family: "JetBrains Mono", Consolas, monospace;
}

.similar-card__rank {
  color: var(--ind-accent-bright);
  font-weight: 700;
  font-size: 12px;
}

.similar-card__id {
  flex: 1;
  color: var(--ind-text);
  font-size: 12.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.similar-card__score {
  color: #6ee7b7;
  font-size: 12px;
  font-weight: 600;
}

.similar-card__meta {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--ind-text-secondary);
}

.similar-card__reasons {
  font-size: 11.5px;
  color: var(--ind-text-regular);
  line-height: 1.4;
}

.drawing-preview-wrap {
  background: #ffffff;
  border-radius: 6px;
  padding: 12px;
  display: flex;
  justify-content: center;
  max-height: 72vh;
  overflow: auto;
}

.drawing-preview-img {
  max-width: 100%;
  height: auto;
}

.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 10px;
}

.history-item__main {
  flex: 1;
  min-width: 0;
  cursor: pointer;
}

.history-item__main:hover .history-item__title {
  color: var(--ind-accent-bright);
}

.history-item__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ind-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
  font-size: 11px;
  color: var(--ind-text-secondary);
  font-family: "JetBrains Mono", Consolas, monospace;
}

.metrics-kpi-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.kpi-box {
  background: var(--ind-bg-elevated);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 12px;
}

.kpi-label {
  font-size: 11.5px;
  color: var(--ind-text-secondary);
  margin-bottom: 4px;
}

.kpi-val {
  font-size: 18px;
  font-weight: 700;
  font-family: "JetBrains Mono", Consolas, monospace;
  color: var(--ind-text);
}
</style>
