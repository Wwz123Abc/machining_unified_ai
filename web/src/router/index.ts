import { createRouter, createWebHistory } from "vue-router";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", redirect: "/model-search" },
    {
      path: "/model-search",
      name: "model-search",
      component: () => import("@/pages/ModelSearch.vue"),
    },
    {
      path: "/catalog",
      name: "catalog",
      component: () => import("@/pages/CatalogBrowser.vue"),
    },
    {
      path: "/text-to-cad",
      name: "text-to-cad",
      component: () => import("@/pages/TextToCad.vue"),
    },
  ],
});

export default router;
