<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";

const route = useRoute();
const router = useRouter();

function onSelect(index: string) {
  router.push(index);
}
</script>

<template>
  <el-container direction="vertical" style="height: 100vh">
    <el-header class="app-header">
      <div class="app-header__brand">
        <span class="app-header__kicker">Machining Unified</span>
        <span class="app-header__title">工艺智核检索</span>
      </div>
      <el-menu mode="horizontal" :default-active="route.path" :ellipsis="false" @select="onSelect">
        <el-menu-item index="/model-search">模型检索</el-menu-item>
        <el-menu-item index="/catalog">零件库</el-menu-item>
        <el-menu-item index="/text-to-cad">文本建模</el-menu-item>
      </el-menu>
    </el-header>
    <el-main class="app-main" :class="{ 'app-main--studio': route.path === '/text-to-cad' }">
      <router-view />
    </el-main>
  </el-container>
</template>

<style scoped>
.app-header {
  display: flex;
  align-items: center;
  gap: 32px;
  height: 56px;
}
.app-header__brand {
  display: flex;
  align-items: baseline;
  gap: 10px;
  white-space: nowrap;
}
.app-header__kicker {
  color: var(--ind-accent-bright);
  font-size: 11px;
  letter-spacing: 0.14em;
  font-weight: 700;
  text-transform: uppercase;
}
.app-header__title {
  color: var(--ind-text);
  font-size: 17px;
  font-weight: 650;
  letter-spacing: 0.01em;
}
.el-menu--horizontal {
  border-bottom: none !important;
  flex: 1;
}
.app-main--studio {
  padding: 8px 10px !important;
  overflow: hidden !important;
  height: calc(100vh - 56px);
  box-sizing: border-box;
}
</style>

<style>
html,
body {
  margin: 0;
  padding: 0;
  overflow-x: hidden;
}
</style>
