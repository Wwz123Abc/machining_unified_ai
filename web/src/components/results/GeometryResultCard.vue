<script setup lang="ts">
// 复用于 identical（指纹全等）与 geometry（几何相似）两个分区——
// 两者是同一个 GeometryHit 形状，只是标题与依据文案不同（对齐
// ui/retrieval_components.py 的 render_step_results：同一个两列网格里
// 用 kind 区分"身份依据"还是"相似依据"，不是两套组件）。
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";
import KgRelations from "@/components/results/KgRelations.vue";
import FeedbackButton from "@/components/results/FeedbackButton.vue";
import type { GeometryHit } from "@/api/types";

const props = defineProps<{
  hit: GeometryHit;
  kind: "identical" | "geometry";
  rank: number;
  query: string;
}>();

const metadataParts = (() => {
  const parts: string[] = [];
  if (props.hit.volume_mm3 !== null) parts.push(`体积 ≈ ${(props.hit.volume_mm3 / 1000).toFixed(1)} cm³`);
  if (props.hit.updated_at) parts.push(`更新于 ${props.hit.updated_at.slice(0, 10)}`);
  return parts.join(" ｜");
})();
</script>

<template>
  <el-card shadow="never" class="result-card">
    <template #header>
      <div class="result-card__title">
        <span v-if="kind === 'identical'">{{ rank }}. {{ hit.part_id }} · 指纹全等</span>
        <span v-else>{{ rank }}. {{ hit.part_id }} · 几何相似度 <b>{{ hit.score.toFixed(3) }}</b></span>
      </div>
      <div class="result-card__caption">资料组：{{ hit.model_group_id }} ｜来源：{{ hit.source_file || hit.file_name }}</div>
      <div v-if="metadataParts" class="result-card__caption">{{ metadataParts }}</div>
    </template>
    <StepViewer3D :part-id="hit.part_id" :height="260" />
    <p class="result-card__reasons">
      {{ kind === "identical" ? "身份依据：" : "相似依据：" }}{{ hit.reasons.join("；") || "可比较字段有限" }}
    </p>
    <!-- 知识图谱关联只对相似候选展示，对齐 render_step_results：identical
         区是"指纹全等"的强身份信号，不需要再叠加图谱候选去解释它。 -->
    <KgRelations v-if="kind === 'geometry'" :part-id="hit.part_id" />
    <FeedbackButton :part-id="hit.part_id" :query="query" :result-snapshot="hit" />
  </el-card>
</template>

<style scoped>
.result-card { height: 100%; }
.result-card__title { font-weight: 600; font-size: 14px; }
.result-card__caption { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 2px; word-break: break-all; }
.result-card__reasons { font-size: 13px; margin: 10px 0 0; line-height: 1.6; }
</style>
