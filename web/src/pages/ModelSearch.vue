<script setup lang="ts">
// W2 占位：三检索分支 + 证据分层结果区，待 W2 工作项实现。
// 下方多卡片网格是 W4（Three.js 3D 查看器）的验收现场：真实 part_id
// 直接打 /mesh/{part_id}，验证多画布同屏不卡顿；W2 落地后这里会替换成
// 真实检索结果卡片，StepViewer3D 组件本身保留复用。
import StepViewer3D from "@/components/viewer3d/StepViewer3D.vue";

const previewPartIds = [
  "630DTXT806-300-000",
  "110021025401-J-CRB06-D65-NM",
  "110031006401 AB725-10-prox-KJ-0528",
  "130013176701-jiliyuanjian-KJ-0528",
  "CMCT5-160-099B-prox-KJ-0528",
  "fujian -WAD72-D60-M16-L100-002-a032130-h-KJ-0528",
];
</script>

<template>
  <div>
    <h2>模型检索</h2>
    <p>W2 待实现：文字 / STEP / 图片三入口。</p>
    <h3 style="margin-top: 24px">W4 验收：3D 查看器多卡片网格</h3>
    <div
      style="
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
        gap: 16px;
        margin-top: 12px;
      "
    >
      <div v-for="partId in previewPartIds" :key="partId">
        <StepViewer3D :part-id="partId" />
        <div style="font-size: 12px; color: var(--el-text-color-secondary); margin-top: 4px; word-break: break-all">
          {{ partId }}
        </div>
      </div>
    </div>
  </div>
</template>
