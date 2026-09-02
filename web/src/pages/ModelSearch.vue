<script setup lang="ts">
// 模型检索工作区（工业化计划 W2 + W5）：文字 / STEP / 图片三个入口，
// 结果按证据类型分区展示，不合并排序——与 Streamlit 版
// app_pages/model_search.py 的行为对齐（详细字段级对照见各
// ResultCard 组件与 api/types.ts 的注释）。文字分支已接入 N1-N4
// （自然语言理解翻译层 + LLM 重排 + 追问闭环），知识图谱关联随
// GeometryResultCard 的相似候选展示。
import { ref, computed } from "vue";
import { ElMessage } from "element-plus";
import type { UploadFile, UploadInstance } from "element-plus";
import { ApiError, clarifyTextSearch, searchImage, searchStep, searchText } from "@/api/client";
import { useModelSearchStore, type QueryMode } from "@/stores/modelSearch";
import GeometryResultCard from "@/components/results/GeometryResultCard.vue";
import HybridResultCard from "@/components/results/HybridResultCard.vue";
import VisualResultCard from "@/components/results/VisualResultCard.vue";
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";

const store = useModelSearchStore();

const queryText = ref("");
// 自然语言理解常开、界面不露开关（用户要求，2026-08-24）：不是删掉功能，
// 只是不再让用户自己决定开不开——nlEnabled 恒为 true，接口调用方式不变，
// 需要关闭时把这行改回 ref(false) 并把下面的复选框加回模板即可。
const nlEnabled = ref(true);
const rerankEnabled = ref(false);
// 类别手动选择（半个固定模板）：与 cad/extraction.classify_part_family
// 的 6 个几何族一一对应，值留空表示"不限"。用户手选时后端会跳过 LLM
// 猜测直接使用这个值，消除"LLM 把类别猜错导致正确记录被过滤掉"这类
// 失败模式（对齐 CatalogBrowser.vue 的 FAMILY_CODE_BY_LABEL 同一份映射）。
const categoryOptions: { label: string; value: string }[] = [
  { label: "轴类零件", value: "shaft" },
  { label: "套筒/衬套类零件", value: "sleeve" },
  { label: "板件/法兰类零件", value: "plate" },
  { label: "箱体/支架类零件", value: "housing" },
  { label: "复杂机械零件", value: "complex" },
  { label: "通用机械零件", value: "general" },
];
const categoryFilter = ref<string | null>(null);
const stepUploadRef = ref<UploadInstance>();
const imageUploadRef = ref<UploadInstance>();
const stepFile = ref<File | null>(null);
const imageFile = ref<File | null>(null);
const imagePreviewUrl = ref<string | null>(null);
const submitError = ref<string | null>(null);
const statusLabel = ref<string | null>(null);
const clarificationAnswer = ref("");
const clarificationLoading = ref(false);

// 图片检索暂时隐藏（用户要求，2026-08-23）：只是不在入口露出，
// searchImage/VisualResultCard 等底层实现原样保留，随时可以把这一行
// 加回来恢复入口，不需要重新实现。
const modeOptions: { label: string; value: QueryMode }[] = [
  { label: "文字描述", value: "text" },
  { label: "STEP 模型", value: "step" },
];

function onStepFileChange(file: UploadFile) {
  stepFile.value = file.raw ?? null;
}

function onImageFileChange(file: UploadFile) {
  imageFile.value = file.raw ?? null;
  if (imagePreviewUrl.value) URL.revokeObjectURL(imagePreviewUrl.value);
  imagePreviewUrl.value = file.raw ? URL.createObjectURL(file.raw) : null;
}

async function onSubmit() {
  submitError.value = null;

  if (store.mode === "text" && !queryText.value.trim()) {
    submitError.value = "请先输入零件描述。";
    return;
  }
  if (store.mode === "step" && !stepFile.value) {
    submitError.value = "请先上传查询文件。";
    return;
  }
  if (store.mode === "image" && !imageFile.value) {
    submitError.value = "请先上传查询文件。";
    return;
  }

  store.loading = true;
  statusLabel.value = null;
  try {
    if (store.mode === "text") {
      // 新查询开始，任何上一轮悬挂的追问都已经过时（对齐 Streamlit 版：
      // 不清掉的话，提交一个全新问题后页面上还会挂着上一个问题的追问框）。
      store.clarification = null;
      statusLabel.value = rerankEnabled.value
        ? "正在执行检索与 LLM 重排"
        : nlEnabled.value
          ? "正在执行自然语言翻译与结构化检索"
          : "正在执行中文语义与工程混合检索";
      const result = await searchText(
        queryText.value.trim(),
        store.topK,
        nlEnabled.value,
        rerankEnabled.value,
        categoryFilter.value,
      );
      if (result.needs_clarification) {
        store.clarification = {
          originalQuery: queryText.value.trim(),
          question: result.clarification_question ?? "",
          nlEnabled: nlEnabled.value,
        };
        store.textResult = null;
      } else {
        store.setTextResult(result, queryText.value.trim());
      }
    } else if (store.mode === "step") {
      statusLabel.value = "正在解析 STEP 并执行多路检索";
      const file = stepFile.value as File;
      const result = await searchStep(file, store.topK);
      store.setStepResult(result, file.name);
    } else {
      const file = imageFile.value as File;
      const items = await searchImage(file, store.topK, (status) => {
        statusLabel.value = status === "submitting" ? "正在提交视觉检索任务" : "正在等待视觉检索完成";
      });
      store.setImageResult(items, imagePreviewUrl.value ?? "");
    }
  } catch (error) {
    const message = error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error);
    submitError.value = `检索失败：${message}`;
    ElMessage.error(submitError.value);
  } finally {
    store.loading = false;
    statusLabel.value = null;
  }
}

async function onSubmitClarification() {
  if (!store.clarification) return;
  clarificationLoading.value = true;
  try {
    const result = await clarifyTextSearch(
      store.clarification.originalQuery,
      clarificationAnswer.value.trim(),
      store.clarification.nlEnabled,
      store.topK,
    );
    if (result.needs_clarification) {
      store.clarification = {
        originalQuery: store.clarification.originalQuery,
        question: result.clarification_question ?? "",
        nlEnabled: store.clarification.nlEnabled,
      };
    } else {
      const originalQuery = store.clarification.originalQuery;
      store.clarification = null;
      store.setTextResult(result, `${originalQuery}（补充：${clarificationAnswer.value.trim()}）`);
    }
    clarificationAnswer.value = "";
  } catch (error) {
    const message = error instanceof ApiError ? error.message : String(error);
    ElMessage.error(`补充检索失败：${message}`);
  } finally {
    clarificationLoading.value = false;
  }
}

const showTextResults = computed(() => store.mode === "text" && store.textResult !== null);
const showStepResults = computed(() => store.mode === "step" && store.stepResult !== null);
const showImageResults = computed(() => store.mode === "image" && store.imageResult !== null);
const showClarification = computed(() => store.mode === "text" && store.clarification !== null);

const nlRecognizedCaption = computed(() => {
  const structured = store.textResult?.nl_structured;
  if (!structured) return null;
  const parts: string[] = [];
  if (structured.part_id) parts.push(`图号=${structured.part_id}`);
  if (structured.raw_category_label) parts.push(`类别=${structured.raw_category_label}`);
  for (const [key, value] of Object.entries(structured.attributes)) parts.push(`${key}=${value}`);
  if (structured.keywords) parts.push(`关键词=${structured.keywords}`);
  return parts.length ? parts.join(", ") : "未识别出结构化字段，按关键词检索";
});
</script>

<template>
  <div class="model-search">
    <h2>模型检索</h2>

    <el-card shadow="never" class="workbench">
      <el-form label-position="top">
        <el-form-item label="查询方式">
          <el-radio-group v-model="store.mode">
            <el-radio-button v-for="opt in modeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="store.mode === 'text'" label="零件描述">
          <el-input v-model="queryText" type="textarea" :rows="2" placeholder="例如：带键槽的轴类零件" />
        </el-form-item>

        <el-form-item v-if="store.mode === 'text'" label="类别（可选）">
          <el-select v-model="categoryFilter" clearable placeholder="不限" style="max-width: 240px">
            <el-option v-for="opt in categoryOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <div class="workbench__hint">手动选定类别会跳过自然语言猜测，直接按这个类别过滤，更准但不影响材料等其它条件。</div>
        </el-form-item>

        <el-form-item v-else-if="store.mode === 'step'" label="STEP 文件（.step / .stp）">
          <el-upload
            ref="stepUploadRef"
            :auto-upload="false"
            :limit="1"
            accept=".step,.stp"
            :on-change="onStepFileChange"
            :on-remove="() => (stepFile = null)"
          >
            <el-button>选择文件</el-button>
          </el-upload>
        </el-form-item>

        <el-form-item v-else label="零件图片">
          <el-upload
            ref="imageUploadRef"
            :auto-upload="false"
            :limit="1"
            accept="image/*"
            list-type="picture"
            :on-change="onImageFileChange"
            :on-remove="() => { imageFile = null; imagePreviewUrl = null; }"
          >
            <el-button>选择图片</el-button>
          </el-upload>
        </el-form-item>

        <el-form-item label="返回数量上限">
          <el-slider v-model="store.topK" :min="1" :max="8" show-input style="max-width: 360px" />
          <div class="workbench__hint">实际返回数由分数断崖自动截断决定，可能少于这个上限；这里只设置硬顶。</div>
        </el-form-item>

        <el-form-item v-if="store.mode === 'text'">
          <el-checkbox v-model="rerankEnabled">LLM 重排（可能触发追问）</el-checkbox>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" :loading="store.loading" @click="onSubmit">
            {{ store.loading ? (statusLabel || "检索中…") : "开始检索" }}
          </el-button>
        </el-form-item>
      </el-form>

      <el-alert v-if="submitError" :title="submitError" type="error" show-icon :closable="false" style="margin-top: 8px" />
    </el-card>

    <!-- N4 追问：LLM 重排判定候选信息不足时挂起，补充后重新检索 -->
    <el-card v-if="showClarification" shadow="never" class="clarification">
      <h4>LLM 重排：候选信息不足，需要你补充</h4>
      <p>{{ store.clarification!.question }}</p>
      <el-input v-model="clarificationAnswer" placeholder="补充信息" style="max-width: 400px" />
      <el-button type="primary" :loading="clarificationLoading" style="margin-top: 8px" @click="onSubmitClarification">
        补充后重新检索
      </el-button>
    </el-card>

    <!-- 文字检索结果：只展示 hybrid 或 reranked 区，semantic 分支不单独展示
         （对齐 Streamlit 2026-08-17 起的既有决定，见 CLAUDE.md 第 12 节） -->
    <div v-if="showTextResults" class="results-section">
      <p v-if="nlRecognizedCaption" class="results-section__caption">自然语言识别结果：{{ nlRecognizedCaption }}</p>
      <p v-else-if="store.textResult!.nl_note" class="results-section__caption">自然语言理解：{{ store.textResult!.nl_note }}</p>

      <template v-if="store.textResult!.reranked">
        <h3>LLM 重排结果</h3>
        <p v-if="store.textResult!.families?.length" class="results-section__caption">
          候选零件族路由：{{ store.textResult!.families!.join("、") }}
        </p>
        <p v-if="store.textResult!.rerank_degraded_reason" class="results-section__caption">
          重排未生效：{{ store.textResult!.rerank_degraded_reason }}（以下为原始检索顺序）
        </p>
        <el-empty v-if="!store.textResult!.reranked!.length" description="没有可展示的候选。" />
        <div v-else class="results-grid">
          <HybridResultCard v-for="(hit, index) in store.textResult!.reranked!" :key="hit.part_id" :hit="hit" :rank="index + 1" :query="store.textQuery" />
        </div>
      </template>
      <template v-else>
        <h3>工程混合排序结果</h3>
        <p v-if="store.textResult!.families?.length" class="results-section__caption">
          候选零件族路由：{{ store.textResult!.families!.join("、") }}
        </p>
        <el-alert
          v-if="store.textResult!.hybrid?.some((h) => h.retrieval_warning)"
          :title="store.textResult!.hybrid!.find((h) => h.retrieval_warning)!.retrieval_warning!"
          type="warning"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
        />
        <el-empty v-if="!store.textResult!.hybrid?.length" description="工程混合检索没有返回模型。" />
        <div v-else class="results-grid">
          <HybridResultCard v-for="(hit, index) in store.textResult!.hybrid" :key="hit.part_id" :hit="hit" :rank="index + 1" :query="store.textQuery" />
        </div>
      </template>
    </div>

    <!-- STEP 检索结果：查询文件预览固定占第一格，之后是身份区（指纹全等）
         + 相似区（几何相似），语义分支不单独展示。三列定宽网格（一行三个），
         与文字/图片结果共用的自适应网格分开，因为这里需要"预览始终在最前"
         这个固定顺序，auto-fill 在窄屏下会打乱这个顺序观感。 -->
    <div v-if="showStepResults" class="results-section">
      <h3>检索结果</h3>
      <p class="results-section__caption">查询文件：{{ store.stepResult!.queryFileName }}</p>
      <p v-if="!store.stepResult!.data.identical.length" class="results-section__caption">
        未发现与查询指纹全等的模型，以下为按几何相似度排序的候选。
      </p>
      <el-empty
        v-if="!store.stepResult!.data.identical.length && !store.stepResult!.data.geometry.length"
        description="CAD 目录中没有可比较的模型。"
      />
      <div v-else class="results-grid results-grid--step">
        <el-card shadow="never" class="result-card">
          <template #header>
            <div class="result-card__title">上传的查询文件</div>
            <div class="result-card__caption">{{ store.stepResult!.queryFileName }}</div>
          </template>
          <StepViewer3D :payload="store.stepResult!.data.query_mesh" :height="260" />
        </el-card>
        <GeometryResultCard
          v-for="(hit, index) in store.stepResult!.data.identical"
          :key="'identical-' + hit.part_id"
          :hit="hit"
          kind="identical"
          :rank="index + 1"
          :query="store.stepResult!.queryFileName"
        />
        <GeometryResultCard
          v-for="(hit, index) in store.stepResult!.data.geometry"
          :key="'geometry-' + hit.part_id"
          :hit="hit"
          kind="geometry"
          :rank="index + 1"
          :query="store.stepResult!.queryFileName"
        />
      </div>
    </div>

    <!-- 图片检索结果 -->
    <div v-if="showImageResults" class="results-section">
      <h3>视觉逐模型比对结果</h3>
      <img v-if="store.imageResult!.queryImageUrl" :src="store.imageResult!.queryImageUrl" alt="查询图片" class="query-image" />
      <el-empty v-if="!store.imageResult!.items.length" description="视觉检索没有返回模型。" />
      <div v-else class="results-grid">
        <VisualResultCard v-for="(hit, index) in store.imageResult!.items" :key="hit.part_id" :hit="hit" :rank="index + 1" query="[图片检索]" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.model-search { max-width: 1100px; }
.workbench { margin: 16px 0 24px; }
.workbench__hint { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 4px; }
.clarification { margin: 0 0 24px; }
.clarification h4 { margin: 0 0 8px; }
.results-section { margin-top: 28px; }
.results-section__caption { font-size: 13px; color: var(--el-text-color-secondary); margin: 4px 0 12px; }
.results-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
/* STEP 检索结果固定一行三个：查询预览必须排在第一格，auto-fill 在窄屏下
   会让候选先换行、预览顺序看着就乱了，所以这里不用自适应列数。 */
.results-grid--step { grid-template-columns: repeat(3, 1fr); }
@media (max-width: 720px) {
  .results-grid--step { grid-template-columns: 1fr; }
}
.query-image { max-width: 320px; display: block; margin-bottom: 16px; border-radius: var(--el-border-radius-base); }
.result-card { height: 100%; }
.result-card__title { font-weight: 600; font-size: 14px; }
.result-card__caption { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 2px; word-break: break-all; }
</style>
