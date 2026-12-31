<script setup lang="ts">
// 零件库页（工业化计划 W3）：数据状态 + 目录浏览（508 条，客户端分页/筛选，
// 见 api/service.py 的 /catalog/rows 端点注释——规模不到 ANN 索引门槛，
// 不值得为分页/筛选单独设计服务端查询协议）+ 缩略图 + 分类人工复核回写。
// 对照 machining_unified/ui/status_components.py 的 render_catalog_page 逐条实现。
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  getCatalogOverview,
  getCatalogRows,
  saveClassificationOverride,
  searchSimilarFromCatalog,
  thumbnailUrl,
} from "@/api/catalog";
import { ApiError } from "@/api/client";
import type { CatalogOverview, CatalogRow } from "@/api/catalogTypes";
import type { GeometryHit } from "@/api/types";
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";
import GeometryResultCard from "@/components/results/GeometryResultCard.vue";

// 与 knowledge/manifests.KNOWN_PART_FAMILIES 一一对应，人工复核只能选这六个。
const FAMILY_CODE_BY_LABEL: Record<string, string> = {
  轴类: "shaft",
  套筒: "sleeve",
  板件: "plate",
  箱体: "housing",
  复杂: "complex",
  通用: "general",
};
const FAMILY_OPTIONS = Object.keys(FAMILY_CODE_BY_LABEL);

const overview = ref<CatalogOverview | null>(null);
const rows = ref<CatalogRow[]>([]);
const loading = ref(true);
const loadError = ref<string | null>(null);

// 四层合并"分类"筛选（身份为主分类）：值是 category_options 里的 code
// （族代码 / 外购件类别名 / prefix:{前缀}），不是展示文本——展示文本随
// "（自动）"徽标或两段式前缀系列变化，code 是稳定筛选键。
const categoryFilter = ref<string[]>([]);
const keywordFilter = ref("");
const onlyDesign = ref(false);
const assemblyFilter = ref<string[]>([]);
const vendorCategoryFilter = ref<string[]>([]);
const onlyVendor = ref(false);

const currentPage = ref(1);
const pageSize = 20;

watch(
  [categoryFilter, keywordFilter, onlyDesign, assemblyFilter, onlyVendor, vendorCategoryFilter],
  () => {
    currentPage.value = 1;
  },
);

const assemblyOptions = computed(() =>
  Array.from(new Set(rows.value.map((r) => r.origin_assembly).filter((v): v is string => !!v))).sort(),
);

const filteredRows = computed(() =>
  rows.value.filter((row) => {
    if (categoryFilter.value.length && !categoryFilter.value.includes(row.code)) return false;
    if (keywordFilter.value) {
      const haystack = `${row.part_id} ${row.file_name}`.toLowerCase();
      if (!haystack.includes(keywordFilter.value.toLowerCase())) return false;
    }
    if (onlyDesign.value && !row.has_design) return false;
    if (assemblyFilter.value.length && !assemblyFilter.value.includes(row.origin_assembly ?? "")) return false;
    if (onlyVendor.value && !row.is_vendor_part) return false;
    if (vendorCategoryFilter.value.length && !vendorCategoryFilter.value.includes(row.vendor_category ?? "")) return false;
    return true;
  }),
);

const pagedRows = computed(() => {
  const start = (currentPage.value - 1) * pageSize;
  return filteredRows.value.slice(start, start + pageSize);
});

const selectedRow = ref<CatalogRow | null>(null);
const similarResults = ref<GeometryHit[] | null>(null);
const similarLoading = ref(false);
const overrideFamily = ref("");
const overrideSaving = ref(false);

let similarReqSeq = 0;

function onRowClick(row: CatalogRow) {
  similarReqSeq += 1;
  selectedRow.value = row;
  similarResults.value = null;
  overrideFamily.value = row.family;
}

async function onSearchSimilar() {
  if (!selectedRow.value) return;
  const targetPartId = selectedRow.value.part_id;
  const reqSeq = ++similarReqSeq;
  similarLoading.value = true;
  try {
    const res = await searchSimilarFromCatalog(targetPartId, 5);
    if (reqSeq !== similarReqSeq || selectedRow.value?.part_id !== targetPartId) return;
    similarResults.value = res;
  } catch (error) {
    if (reqSeq !== similarReqSeq) return;
    const message = error instanceof ApiError ? error.message : String(error);
    ElMessage.error(`检索失败：${message}`);
  } finally {
    if (reqSeq === similarReqSeq) {
      similarLoading.value = false;
    }
  }
}

async function onSaveOverride() {
  if (!selectedRow.value) return;
  overrideSaving.value = true;
  try {
    const code = FAMILY_CODE_BY_LABEL[overrideFamily.value];
    await saveClassificationOverride(selectedRow.value.part_id, code);
    ElMessage.success("已保存，下次运行 build_cad_catalog.py 重建目录后生效。");
  } catch (error) {
    const message = error instanceof ApiError ? error.message : String(error);
    ElMessage.error(`保存失败：${message}`);
  } finally {
    overrideSaving.value = false;
  }
}

onMounted(async () => {
  try {
    const [overviewData, rowsData] = await Promise.all([getCatalogOverview(), getCatalogRows()]);
    overview.value = overviewData;
    rows.value = rowsData;
  } catch (error) {
    loadError.value = error instanceof ApiError ? error.message : String(error);
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div class="catalog-browser">
    <h2>零件库</h2>
    <p class="catalog-browser__caption">浏览可检索 CAD 目录，查看预览图，按分类、来源装配等条件筛选。</p>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" style="margin-bottom: 16px" />
    <el-skeleton v-if="loading" :rows="4" animated />

    <template v-else-if="overview">
      <div class="overview-grid">
        <el-statistic title="CAD 目录" :value="overview.catalog_count" suffix="条" />
        <el-statistic
          v-for="store in overview.stores"
          :key="store.key"
          :title="store.key"
          :value="store.count ?? 0"
          suffix="条"
        />
        <el-statistic title="带设计属性" :value="overview.attributed_count" suffix="条" />
      </div>
      <el-alert
        v-for="(issue, index) in overview.issues"
        :key="index"
        :title="issue"
        type="warning"
        show-icon
        :closable="false"
        style="margin-top: 8px"
      />
      <p class="catalog-browser__caption" style="margin-top: 8px">
        目录构建 {{ overview.catalog_mtime }} · 完整一致性核对请运行 scripts/check_databases.py
      </p>

      <el-card shadow="never" class="filters">
        <div class="filters__row">
          <el-select v-model="categoryFilter" multiple filterable placeholder="分类" clearable style="width: 260px">
            <el-option v-for="[code, label] in overview.category_options" :key="code" :label="label" :value="code" />
          </el-select>
          <el-input v-model="keywordFilter" placeholder="图号/文件名关键词" style="width: 220px" clearable />
          <el-checkbox v-model="onlyDesign">仅看带设计属性</el-checkbox>
        </div>
        <div class="filters__row">
          <el-select v-model="assemblyFilter" multiple filterable placeholder="来源装配" clearable style="width: 260px">
            <el-option v-for="opt in assemblyOptions" :key="opt" :label="opt" :value="opt" />
          </el-select>
          <el-select v-model="vendorCategoryFilter" multiple placeholder="外购件类别" clearable style="width: 220px">
            <el-option v-for="opt in overview.vendor_category_options" :key="opt" :label="opt" :value="opt" />
          </el-select>
          <el-checkbox v-model="onlyVendor">仅看外购件</el-checkbox>
        </div>
      </el-card>

      <p class="catalog-browser__caption">显示 {{ filteredRows.length }} / {{ rows.length }} 条</p>

      <el-table :data="pagedRows" @row-click="onRowClick" highlight-current-row style="width: 100%">
        <el-table-column label="预览图" width="90">
          <template #default="{ row }">
            <img :src="thumbnailUrl(row.part_id)" alt="缩略图" class="thumb" />
          </template>
        </el-table-column>
        <el-table-column prop="part_id" label="图号" min-width="220" show-overflow-tooltip />
        <el-table-column label="分类" width="160" show-overflow-tooltip>
          <template #default="{ row }: { row: CatalogRow }">
            {{ row.display_category }}<span v-if="row.auto" class="auto-badge">（自动）</span>
          </template>
        </el-table-column>
        <el-table-column prop="vendor_category" label="外购件类别" width="110" />
        <el-table-column prop="origin_assembly" label="来源装配" min-width="180" show-overflow-tooltip />
        <el-table-column prop="updated_at" label="最近更新" width="110" />
      </el-table>
      <el-pagination
        v-model:current-page="currentPage"
        :page-size="pageSize"
        :total="filteredRows.length"
        layout="prev, pager, next, total"
        style="margin-top: 12px"
      />

      <el-card v-if="selectedRow" shadow="never" class="detail-panel">
        <h3>{{ selectedRow.part_id }}</h3>
        <StepViewer3D :part-id="selectedRow.part_id" :height="280" />
        <p class="catalog-browser__caption">
          来源：{{ selectedRow.source_file }} ｜ 被装配共用：{{ selectedRow.shared.join("、") || "仅来源装配" }}
        </p>

        <div class="detail-panel__actions">
          <el-button :loading="similarLoading" @click="onSearchSimilar">以此零件发起检索</el-button>

          <div class="override-form">
            <el-select v-model="overrideFamily" style="width: 160px">
              <el-option v-for="opt in FAMILY_OPTIONS" :key="opt" :label="opt" :value="opt" />
            </el-select>
            <el-button type="primary" :loading="overrideSaving" @click="onSaveOverride">保存分类复核</el-button>
          </div>
        </div>

        <div v-if="similarResults" class="results-grid" style="margin-top: 16px">
          <el-empty v-if="!similarResults.length" description="CAD 目录中没有可比较的模型。" />
          <GeometryResultCard
            v-for="(hit, index) in similarResults"
            :key="hit.part_id"
            :hit="hit"
            kind="geometry"
            :rank="index + 1"
            :query="selectedRow?.part_id ?? ''"
          />
        </div>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.catalog-browser { max-width: 1200px; }
.catalog-browser__caption { font-size: 13px; color: var(--el-text-color-secondary); margin: 4px 0; }
.overview-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 16px; margin: 16px 0; }
.filters { margin: 16px 0; }
.filters__row { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; margin-bottom: 12px; }
.filters__row:last-child { margin-bottom: 0; }
.thumb { width: 64px; height: 64px; object-fit: cover; border-radius: 4px; display: block; }
.auto-badge { color: var(--el-text-color-secondary); font-size: 12px; }
.detail-panel { margin-top: 24px; }
.detail-panel__actions { display: flex; align-items: center; gap: 24px; margin-top: 12px; flex-wrap: wrap; }
.override-form { display: flex; align-items: center; gap: 8px; }
.results-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
</style>
