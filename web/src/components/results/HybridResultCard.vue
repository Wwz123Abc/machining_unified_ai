<script setup lang="ts">
// 同时服务 hybrid 区（工程混合排序）与 reranked 区（W5 的 LLM 重排结果，
// RerankedHit 是 HybridHit 附带一个 reason 字段）——两者字段完全兼容，
// reason 存在时多显示一行"为什么选它"，不存在时就是原来的 hybrid 卡片。
import FeedbackButton from "@/components/results/FeedbackButton.vue";
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";
import type { HybridHit, RerankedHit } from "@/api/types";

defineProps<{ hit: HybridHit | RerankedHit; rank: number; query: string }>();
</script>

<template>
  <el-card shadow="never" class="result-card">
    <template #header>
      <div class="result-card__title">{{ rank }}. {{ hit.part_id }} · {{ hit.family_label }}</div>
      <div class="result-card__caption">
        混合相关度 {{ hit.score.toFixed(3) }} ｜向量 {{ hit.vector_score.toFixed(3) }} ｜
        BM25 {{ hit.lexical_score.toFixed(3) }} ｜族先验 {{ hit.family_prior.toFixed(3) }}
      </div>
    </template>
    <StepViewer3D :part-id="hit.part_id" :height="220" />
    <p v-if="'reason' in hit && hit.reason" class="result-card__line"><b>为什么选它</b>：{{ hit.reason }}</p>
    <p class="result-card__line">证据维度：{{ hit.evidence.join("、") || "无" }}</p>
    <p class="result-card__line">功能候选：{{ hit.functions.join("、") || "无" }}</p>
    <p class="result-card__caption">来源：{{ hit.source_file || "未知" }}</p>
    <FeedbackButton :part-id="hit.part_id" :query="query" :result-snapshot="hit" />
  </el-card>
</template>

<style scoped>
.result-card { height: 100%; }
.result-card__title { font-weight: 600; font-size: 14px; }
.result-card__caption { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 2px; word-break: break-all; }
.result-card__line { font-size: 13px; margin: 6px 0; line-height: 1.6; }
</style>
