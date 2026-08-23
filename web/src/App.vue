<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";

const route = useRoute();
const router = useRouter();

function onSelect(index: string) {
  router.push(index);
}
</script>

<template>
  <el-container style="height: 100vh">
    <el-aside width="220px" style="border-right: 1px solid var(--el-border-color)">
      <div style="padding: 20px 16px 12px; font-weight: 700; font-size: 16px">工艺智核检索</div>
      <el-menu :default-active="route.path" @select="onSelect">
        <el-menu-item index="/model-search">模型检索</el-menu-item>
        <el-menu-item index="/catalog">零件库</el-menu-item>
      </el-menu>
    </el-aside>
    <el-main>
      <router-view />
    </el-main>
  </el-container>
</template>
