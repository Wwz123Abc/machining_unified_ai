<script setup lang="ts">
// 结果反馈闭环（数据补齐与试运行实施方案 D5）：三种结果卡片共用同一个按钮，
// 不为每种卡片各写一份提交逻辑。点击后弹出一个可选的原因输入框，取消不提交。
import { ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { submitFeedback } from "@/api/client";

const props = defineProps<{
  partId: string;
  query: string;
  // 各结果卡片的 hit 类型是具名接口（GeometryHit/HybridHit/VisualHit 等），
  // 没有索引签名，收窄成 Record<string, unknown> 会被 TS 拒绝；这里只是
  // 原样透传给 submitFeedback 做 JSON 序列化，用 unknown 足够、不需要收窄。
  resultSnapshot: unknown;
}>();

const submitting = ref(false);
const done = ref(false);

async function onClick() {
  if (done.value || submitting.value) return;
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt("哪里不对？（可留空直接提交）", "标记这条不对", {
      confirmButtonText: "提交",
      cancelButtonText: "取消",
      inputPlaceholder: "例如：不是同一类零件 / 材料不对 / 尺寸差太多",
    });
    reason = value ?? "";
  } catch {
    return; // 用户点了取消，不提交
  }
  submitting.value = true;
  try {
    await submitFeedback(props.partId, props.query, props.resultSnapshot, reason);
    done.value = true;
    ElMessage.success("已记录，谢谢反馈");
  } catch (error) {
    ElMessage.error(`反馈提交失败：${error instanceof Error ? error.message : String(error)}`);
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <el-button size="small" text :disabled="done" :loading="submitting" class="feedback-button" @click="onClick">
    {{ done ? "已反馈，谢谢" : "标记这条不对" }}
  </el-button>
</template>

<style scoped>
.feedback-button { margin-top: 6px; color: var(--el-text-color-secondary); }
</style>
