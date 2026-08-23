<script setup lang="ts">
// 知识图谱关联（工业化计划 W5）：facts（导入资料事实）与 candidates
// （几何规则候选，未确认）分开展示，不合并——对齐
// ui/retrieval_components.py 的 render_graph_relations。
import { onMounted, ref } from "vue";
import { getKgRelations } from "@/api/client";
import type { KgRelation } from "@/api/types";

const props = defineProps<{ partId: string }>();

const loading = ref(true);
const ready = ref(false);
const facts = ref<KgRelation[]>([]);
const candidates = ref<KgRelation[]>([]);

onMounted(async () => {
  try {
    const data = await getKgRelations(props.partId);
    ready.value = data.ready;
    facts.value = data.facts;
    candidates.value = data.candidates;
  } catch {
    ready.value = false;
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div class="kg-relations" v-if="!loading">
    <p v-if="!ready" class="kg-relations__note">知识图谱正在后台构建（首次访问或目录刚更新），完成后刷新页面可见关联关系。</p>
    <el-collapse v-else-if="facts.length || candidates.length">
      <el-collapse-item title="知识图谱关联">
        <template v-if="facts.length">
          <p class="kg-relations__caption">导入资料事实（装配 BOM / 工程图）</p>
          <p v-for="(item, index) in facts" :key="'fact-' + index" class="kg-relations__line">
            • {{ item.relation }}：{{ item.node }}
          </p>
        </template>
        <template v-if="candidates.length">
          <p class="kg-relations__caption">几何规则候选（需人工确认）</p>
          <p v-for="(item, index) in candidates" :key="'cand-' + index" class="kg-relations__line">
            • {{ item.relation }}：{{ item.node }}
          </p>
        </template>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<style scoped>
.kg-relations { margin-top: 8px; font-size: 12.5px; }
.kg-relations__note { color: var(--el-text-color-secondary); }
.kg-relations__caption { color: var(--el-text-color-secondary); margin: 6px 0 2px; }
.kg-relations__line { margin: 2px 0; }
</style>
