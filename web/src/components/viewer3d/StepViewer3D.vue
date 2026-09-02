<script setup lang="ts">
// STEP 三维查看器（工业化计划 W4）：真实网格、可拖动旋转、滚轮缩放、自动旋转。
// 行为对齐 machining_unified/cad/viewer.py 的 Streamlit 自定义组件——
// 拖动/滚轮即视为用户接管，永久停止自动旋转；只有滚入视口的画布才渲染，
// 避免一次结果页多张卡片同时跑渲染循环拖垮帧率。
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

// 两种取网格的方式二选一：partId 走既有的 /mesh/{part_id} 服务端接口
// （目录里的模型）；payload 直接吃调用方已经拿到的网格数据（查询上传的
// STEP 文件——服务端用完即删、没有 part_id 可查，检索响应里已经带回
// 现算好的网格，不需要再发一次请求）。两者同时存在时 payload 优先。
const props = withDefaults(
  defineProps<{
    partId?: string;
    payload?: { vertices: number[]; indices: number[] } | null;
    height?: number;
  }>(),
  { height: 260 },
);

const container = ref<HTMLDivElement | null>(null);
const canvas = ref<HTMLCanvasElement | null>(null);
const status = shallowRef<"loading" | "ready" | "error">("loading");
const errorMessage = ref("");

let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let mesh: THREE.Mesh | null = null;
let frameHandle: number | null = null;
let resizeObserver: ResizeObserver | null = null;
let intersectionObserver: IntersectionObserver | null = null;
let visible = false;
let meshPayload: { vertices: number[]; indices: number[] } | null = null;

// 与 cad/viewer.py 的滚轮缩放上下限（0.35~4 倍）同一量级，换算成 OrbitControls
// 的距离约束：初始相机距离 2.4，最近/最远对应大致同样的可视范围。
const BASE_DISTANCE = 2.4;
const MIN_DISTANCE = BASE_DISTANCE / 4;
const MAX_DISTANCE = BASE_DISTANCE / 0.35;

async function fetchMesh(partId: string) {
  status.value = "loading";
  errorMessage.value = "";
  try {
    const response = await fetch(`/mesh/${encodeURIComponent(partId)}`);
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new Error(body?.detail || `请求失败（${response.status}）`);
    }
    meshPayload = await response.json();
    // 场景构建（含首帧静态渲染）不依赖 IntersectionObserver 是否已经回调过——
    // 卡片一进入 DOM 就可能已经在视口内，规范要求首次观察会补一次回调，但不
    // 值得让"看不看得见"这个信号同时决定"建不建场景"：万一浏览器把这次回调
    // 推迟到下一帧之后，用户会看到卡片长时间空白。可见性只用来控制是否继续
    // 跑动画循环（省 CPU/GPU），不再决定要不要建场景、画首帧。
    buildScene();
    status.value = "ready";
  } catch (error) {
    status.value = "error";
    errorMessage.value = error instanceof Error ? error.message : String(error);
  }
}

function loadPayload(payload: { vertices: number[]; indices: number[] } | null | undefined) {
  if (!payload) {
    status.value = "error";
    errorMessage.value = "三维预览不可用（模型解析失败）";
    return;
  }
  status.value = "loading";
  errorMessage.value = "";
  meshPayload = payload;
  buildScene();
  status.value = "ready";
}

function buildScene() {
  if (!canvas.value || !meshPayload || scene) return;

  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(45, 1, 0.01, 100);
  camera.position.set(BASE_DISTANCE * 0.6, BASE_DISTANCE * 0.5, BASE_DISTANCE * 0.6);

  renderer = new THREE.WebGLRenderer({ canvas: canvas.value, antialias: true });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(meshPayload.vertices, 3));
  geometry.setIndex(meshPayload.indices);
  // 网格顶点逐面独立、不共享，因此逐顶点法线计算得到的正是逐面法线——
  // 天然的平面着色（flat shading），与目录缩略图的 VTK 渲染观感一致。
  geometry.computeVertexNormals();

  const material = new THREE.MeshPhongMaterial({
    color: 0x1a72af,
    specular: 0x0c2d45,
    shininess: 18,
    flatShading: true,
    side: THREE.DoubleSide,
  });
  mesh = new THREE.Mesh(geometry, material);
  scene.add(mesh);

  scene.add(new THREE.AmbientLight(0xffffff, 0.55));
  const key = new THREE.DirectionalLight(0xffffff, 0.9);
  key.position.set(2, 3, 2);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xffffff, 0.35);
  fill.position.set(-2, -1, -1.5);
  scene.add(fill);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.minDistance = MIN_DISTANCE;
  controls.maxDistance = MAX_DISTANCE;
  controls.autoRotate = true;
  // THREE 的 autoRotateSpeed 默认 2.0 对应约 30 秒/圈（60fps 下）；
  // 换算到与 viewer.py 的 0.35 rad/s（约 17.95 秒/圈）同一量级。
  controls.autoRotateSpeed = 3.3;
  controls.addEventListener("start", () => {
    // 用户一旦拖动/缩放即接管，永久停止自动旋转——与 viewer.py 行为一致。
    controls!.autoRotate = false;
  });

  resizeCanvas();
  // 无论此刻是否已经收到可见性回调，先画一帧静态画面——用户在慢网络下
  // 也能立刻看到模型，而不是空白等到下一次 IntersectionObserver 回调。
  if (renderer && scene && camera) renderer.render(scene, camera);
  startLoop();
}

function resizeCanvas() {
  if (!renderer || !camera || !container.value) return;
  const rect = container.value.getBoundingClientRect();
  const width = Math.max(1, rect.width);
  const height = Math.max(1, rect.height);
  renderer.setSize(width, height, false);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
}

function tick() {
  if (!visible) {
    frameHandle = null;
    return;
  }
  controls?.update();
  if (renderer && scene && camera) renderer.render(scene, camera);
  frameHandle = requestAnimationFrame(tick);
}

function startLoop() {
  if (frameHandle === null && visible && renderer) {
    frameHandle = requestAnimationFrame(tick);
  }
}

function stopLoop() {
  if (frameHandle !== null) {
    cancelAnimationFrame(frameHandle);
    frameHandle = null;
  }
}

function disposeScene() {
  stopLoop();
  controls?.dispose();
  mesh?.geometry.dispose();
  (mesh?.material as THREE.Material | undefined)?.dispose();
  renderer?.dispose();
  controls = null;
  mesh = null;
  renderer = null;
  scene = null;
  camera = null;
}

onMounted(() => {
  if (!container.value) return;

  resizeObserver = new ResizeObserver(() => resizeCanvas());
  resizeObserver.observe(container.value);

  intersectionObserver = new IntersectionObserver(
    (entries) => {
      visible = entries.some((entry) => entry.isIntersecting);
      if (visible) {
        if (!scene && meshPayload) buildScene();
        startLoop();
      } else {
        stopLoop();
      }
    },
    { threshold: 0.1 },
  );
  intersectionObserver.observe(container.value);

  if (props.partId) {
    fetchMesh(props.partId);
  } else {
    loadPayload(props.payload);
  }
});

watch(
  () => props.partId,
  (next) => {
    if (!next) return;
    disposeScene();
    meshPayload = null;
    fetchMesh(next);
  },
);

// STEP 检索的"上传的查询文件"预览格走 payload（不是 partId），且不在
// v-for 里、没有 :key，Vue 会复用同一个组件实例——缺这个 watch 时，
// 第二次上传新文件后 payload 变了，但已挂载的实例只在 onMounted 时
// 加载过一次，画面会停留在第一次上传的网格上（实测真实 bug：查询预览
// 显示旧文件，下面用 part_id 重新拉取的结果卡片却正确刷新，两者对不上）。
watch(
  () => props.payload,
  (next) => {
    if (props.partId) return; // partId 存在时以它为准，payload 只是兜底通道
    disposeScene();
    meshPayload = null;
    loadPayload(next);
  },
);

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  intersectionObserver?.disconnect();
  disposeScene();
});
</script>

<template>
  <div ref="container" class="step-viewer" :style="{ height: `${height}px` }">
    <canvas v-show="status === 'ready'" ref="canvas" aria-label="可旋转 STEP 三维模型"></canvas>
    <div v-if="status === 'loading'" class="step-viewer__status">加载三维网格中…</div>
    <div v-else-if="status === 'error'" class="step-viewer__status step-viewer__status--error">
      三维预览不可用：{{ errorMessage }}
    </div>
  </div>
</template>

<style scoped>
.step-viewer {
  position: relative;
  width: 100%;
  border: 1px solid var(--el-border-color);
  border-radius: var(--el-border-radius-base);
  background: var(--el-fill-color-light);
  overflow: hidden;
}
.step-viewer canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
  touch-action: none;
}
.step-viewer canvas:active {
  cursor: grabbing;
}
.step-viewer__status {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  text-align: center;
  padding: 0 12px;
}
.step-viewer__status--error {
  color: var(--el-color-danger);
}
</style>
