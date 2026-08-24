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
    <el-aside width="220px" class="app-sidebar">
      <div class="app-sidebar__brand">
        <div class="app-sidebar__kicker">Machining Unified</div>
        <div class="app-sidebar__title">工艺智核检索</div>
        <div class="app-sidebar__line"></div>
      </div>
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
