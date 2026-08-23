<script setup lang="ts">
import type { HybridHit } from "@/api/types";

defineProps<{ hit: HybridHit; rank: number }>();
</script>

<template>
  <el-card shadow="never" class="result-card">
    <template #header>
      <div class="result-card__title">{{ rank }}. {{ hit.part_id }} · {{ hit.family_label }}</div>
      <div class="result-card__caption">
        混合相关度 {{ hit.score.toFixed(3) }} ｜向量 {{ hit.vector_score.toFixed(3) }} ｜
        BM25 {{ hit.lexical_score.toFixed(3) }} ｜图谱 {{ hit.graph_score.toFixed(3) }}
      </div>
    </template>
    <p class="result-card__line">证据维度：{{ hit.evidence.join("、") || "无" }}</p>
    <p class="result-card__line">功能候选：{{ hit.functions.join("、") || "无" }}</p>
    <p class="result-card__caption">来源：{{ hit.source_file || "未知" }}</p>
  </el-card>
</template>

<style scoped>
.result-card { height: 100%; }
.result-card__title { font-weight: 600; font-size: 14px; }
.result-card__caption { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 2px; word-break: break-all; }
.result-card__line { font-size: 13px; margin: 6px 0; line-height: 1.6; }
</style>
