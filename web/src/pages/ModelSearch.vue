<script setup lang="ts">
// 模型检索工作区（工业化计划 W2）：文字 / STEP / 图片三个入口，
// 结果按证据类型分区展示，不合并排序——与 Streamlit 版
// app_pages/model_search.py 的行为对齐（详细字段级对照见各
// ResultCard 组件与 api/types.ts 的注释）。
//
// 明确不在本次范围内、留作 W5 的部分：自然语言理解翻译层（N1-N3）、
// LLM 重排与追问闭环（N4）——O5 当前的 POST /search/text 只包一层
// search_by_text()，没有暴露 NL/rerank 端点，这里对应留一个禁用的
// 占位开关，不假装功能存在。知识图谱关联（render_graph_relations）
// 同样待 W5 的 GET /kg/{part_id} 落地后再接。
import { ref, computed } from "vue";
import { ElMessage } from "element-plus";
import type { UploadFile, UploadInstance } from "element-plus";
import { ApiError, searchImage, searchStep, searchText } from "@/api/client";
import { useModelSearchStore, type QueryMode } from "@/stores/modelSearch";
import GeometryResultCard from "@/components/results/GeometryResultCard.vue";
import HybridResultCard from "@/components/results/HybridResultCard.vue";
import VisualResultCard from "@/components/results/VisualResultCard.vue";

const store = useModelSearchStore();

const queryText = ref("");
const stepUploadRef = ref<UploadInstance>();
const imageUploadRef = ref<UploadInstance>();
const stepFile = ref<File | null>(null);
const imageFile = ref<File | null>(null);
const imagePreviewUrl = ref<string | null>(null);
const submitError = ref<string | null>(null);
const statusLabel = ref<string | null>(null);

const modeOptions: { label: string; value: QueryMode }[] = [
  { label: "文字描述", value: "text" },
  { label: "STEP 模型", value: "step" },
  { label: "零件图片", value: "image" },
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
      statusLabel.value = "正在执行中文语义与工程混合检索";
      const result = await searchText(queryText.value.trim(), store.topK);
      store.setTextResult(result);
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

const showTextResults = computed(() => store.mode === "text" && store.textResult !== null);
const showStepResults = computed(() => store.mode === "step" && store.stepResult !== null);
const showImageResults = computed(() => store.mode === "image" && store.imageResult !== null);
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

        <el-form-item>
          <el-tooltip content="自然语言理解翻译与 LLM 重排追问：随 W5 一并接入，当前查询走既有工程混合检索">
            <el-checkbox disabled>自然语言理解 / LLM 重排（W5 接入）</el-checkbox>
          </el-tooltip>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" :loading="store.loading" @click="onSubmit">
            {{ store.loading ? (statusLabel || "检索中…") : "开始检索" }}
          </el-button>
        </el-form-item>
      </el-form>

      <el-alert v-if="submitError" :title="submitError" type="error" show-icon :closable="false" style="margin-top: 8px" />
    </el-card>

    <!-- 文字检索结果：只展示 hybrid 区，semantic 分支不单独展示
         （对齐 Streamlit 2026-08-17 起的既有决定，见 CLAUDE.md 第 12 节） -->
    <div v-if="showTextResults" class="results-section">
      <h3>工程混合排序结果</h3>
      <p v-if="store.textResult!.families.length" class="results-section__caption">
        候选零件族路由：{{ store.textResult!.families.join("、") }}
      </p>
      <el-alert
        v-if="store.textResult!.hybrid.some((h) => h.retrieval_warning)"
        :title="store.textResult!.hybrid.find((h) => h.retrieval_warning)!.retrieval_warning!"
        type="warning"
        show-icon
        :closable="false"
        style="margin-bottom: 12px"
      />
      <el-empty v-if="!store.textResult!.hybrid.length" description="工程混合检索没有返回模型。" />
      <div v-else class="results-grid">
        <HybridResultCard v-for="(hit, index) in store.textResult!.hybrid" :key="hit.part_id" :hit="hit" :rank="index + 1" />
      </div>
    </div>

    <!-- STEP 检索结果：身份区（指纹全等）+ 相似区（几何相似）共用同一个网格，
         与 render_step_results 的排布方式一致；语义分支不单独展示。 -->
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
      <div v-else class="results-grid">
        <GeometryResultCard
          v-for="(hit, index) in store.stepResult!.data.identical"
          :key="'identical-' + hit.part_id"
          :hit="hit"
          kind="identical"
          :rank="index + 1"
        />
        <GeometryResultCard
          v-for="(hit, index) in store.stepResult!.data.geometry"
          :key="'geometry-' + hit.part_id"
          :hit="hit"
          kind="geometry"
          :rank="index + 1"
        />
      </div>
    </div>

    <!-- 图片检索结果 -->
    <div v-if="showImageResults" class="results-section">
      <h3>视觉逐模型比对结果</h3>
      <img v-if="store.imageResult!.queryImageUrl" :src="store.imageResult!.queryImageUrl" alt="查询图片" class="query-image" />
      <el-empty v-if="!store.imageResult!.items.length" description="视觉检索没有返回模型。" />
      <div v-else class="results-grid">
        <VisualResultCard v-for="(hit, index) in store.imageResult!.items" :key="hit.part_id" :hit="hit" :rank="index + 1" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.model-search { max-width: 1100px; }
.workbench { margin: 16px 0 24px; }
.workbench__hint { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 4px; }
.results-section { margin-top: 28px; }
.results-section__caption { font-size: 13px; color: var(--el-text-color-secondary); margin: 4px 0 12px; }
.results-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
.query-image { max-width: 320px; display: block; margin-bottom: 16px; border-radius: var(--el-border-radius-base); }
</style>
