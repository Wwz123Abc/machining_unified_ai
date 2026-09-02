<script setup lang="ts">
// Streamlit 版展示的是视觉比对时实际用到的渲染图（hit.preview，PIL Image）；
// O5 的 JSON 接口刻意不回原始像素（api/service.py 的 _visual_hit_to_dict
// 注释："preview 是渲染图，JSON 接口不回原始像素；需要图像时按 source_file
// 去 STEP 源文件重新渲染或走 UI"）。这里选择用已验证过的 StepViewer3D
// 三维查看器代替静态预览图——信息量更大（可旋转查看真实形状），
// 且直接复用 W4 的组件，不需要新开一条"重新渲染成图片"的链路。
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";
import FeedbackButton from "@/components/results/FeedbackButton.vue";
import type { VisualHit } from "@/api/types";

defineProps<{ hit: VisualHit; rank: number; query: string }>();
</script>

<template>
  <el-card shadow="never" class="result-card">
    <template #header>
      <div class="result-card__title">{{ rank }}. {{ hit.part_id }} · 视觉相似度 <b>{{ hit.score.toFixed(3) }}</b></div>
    </template>
    <StepViewer3D :part-id="hit.part_id" :height="260" />
    <p class="result-card__caption">方式：{{ hit.method }} ｜来源：{{ hit.source_file || "未知" }}</p>
    <FeedbackButton :part-id="hit.part_id" :query="query" :result-snapshot="hit" />
  </el-card>
</template>

<style scoped>
.result-card { height: 100%; }
.result-card__title { font-weight: 600; font-size: 14px; }
.result-card__caption { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 10px; word-break: break-all; }
</style>
