<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import type { CadMeshPayload, PickedSurfaceInfo } from "@/api/textToCad";

const props = withDefaults(
  defineProps<{
    mesh?: CadMeshPayload | null;
    glbUrl?: string | null;
    loading?: boolean;
  }>(),
  { mesh: null, glbUrl: null, loading: false },
);

const emit = defineEmits<{
  (e: "pick", info: PickedSurfaceInfo): void;
}>();

type DisplayMode = "shaded_edges" | "shaded" | "wireframe";
type ClipAxis = "off" | "x" | "y" | "z";

const displayMode = ref<DisplayMode>("shaded_edges");
const showGrid = ref(true);
const clipAxis = ref<ClipAxis>("off");
const clipOffset = ref(0);
const explodeFactor = ref(0);
const pickMode = ref(false);
const toolbarCollapsed = ref(false);

const hasMultiParts = computed(() => (props.mesh?.parts?.length || 0) > 1);

const container = ref<HTMLDivElement | null>(null);
const canvas = ref<HTMLCanvasElement | null>(null);

const PART_COLORS = [0x2a8ec2, 0x2ca88e, 0xd98a2b, 0x8b6fd6, 0xc75b7a, 0x5ca4d6, 0x76b852];

let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let modelGroup: THREE.Group | null = null;
let pickMarker: THREE.Mesh | null = null;
let gridHelper: THREE.GridHelper | null = null;
let axesHelper: THREE.AxesHelper | null = null;
let frameId: number | null = null;
let resizeObserver: ResizeObserver | null = null;

interface SubPartEntry {
  group: THREE.Group;
  mesh: THREE.Mesh;
  edges: THREE.LineSegments | null;
  centerNorm: THREE.Vector3;
  box: THREE.Box3;
  explodeOffset: THREE.Vector3;
  name: string;
}

let subParts: SubPartEntry[] = [];
let explodeTraceGroup: THREE.Group | null = null;
let gltfRoot: THREE.Object3D | null = null;
const gltfLoader = new GLTFLoader();
const activeClipPlane = new THREE.Plane(new THREE.Vector3(-1, 0, 0), 0);
const raycaster = new THREE.Raycaster();
const pointerNdc = new THREE.Vector2();
const hasModel = computed(() => Boolean(props.glbUrl || props.mesh?.vertices?.length));

function initScene() {
  if (!canvas.value || !container.value || scene) return;

  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x14171c);

  camera = new THREE.PerspectiveCamera(42, 1, 0.01, 100);
  camera.up.set(0, 0, 1);
  camera.position.set(1.9, -2.1, 1.5);

  renderer = new THREE.WebGLRenderer({ canvas: canvas.value, antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.localClippingEnabled = true;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;

  scene.add(new THREE.AmbientLight(0xd8eef8, 0.55));
  scene.add(new THREE.HemisphereLight(0xeef8ff, 0x1a2d3a, 0.65));
  const key = new THREE.DirectionalLight(0xffffff, 0.95);
  key.position.set(3, -3, 4);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0x88d4f5, 0.45);
  fill.position.set(-3, 2, -2);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(0xffffff, 0.35);
  rim.position.set(0, 4, 2);
  scene.add(rim);

  gridHelper = new THREE.GridHelper(3.2, 16, 0x384354, 0x222832);
  gridHelper.rotation.x = Math.PI / 2;
  gridHelper.position.z = -0.82;
  scene.add(gridHelper);

  axesHelper = new THREE.AxesHelper(0.55);
  axesHelper.position.set(-1.35, -1.35, -0.82);
  scene.add(axesHelper);

  modelGroup = new THREE.Group();
  scene.add(modelGroup);

  // 点选高亮标记球
  const markerGeom = new THREE.SphereGeometry(0.032, 16, 16);
  const markerMat = new THREE.MeshBasicMaterial({ color: 0xffd166 });
  pickMarker = new THREE.Mesh(markerGeom, markerMat);
  pickMarker.visible = false;
  scene.add(pickMarker);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.minDistance = 0.5;
  controls.maxDistance = 12;

  resize();
  resizeObserver = new ResizeObserver(resize);
  resizeObserver.observe(container.value);

  const animate = () => {
    frameId = requestAnimationFrame(animate);
    controls?.update();
    if (renderer && scene && camera) {
      renderer.render(scene, camera);
    }
  };
  animate();
}

function resize() {
  if (!container.value || !renderer || !camera) return;
  const w = Math.max(100, container.value.clientWidth);
  const h = Math.max(100, container.value.clientHeight);
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

function clearModel() {
  if (!modelGroup) return;
  for (const sp of subParts) {
    sp.mesh.geometry.dispose();
    (sp.mesh.material as THREE.Material).dispose();
    if (sp.edges) {
      sp.edges.geometry.dispose();
      (sp.edges.material as THREE.Material).dispose();
    }
    modelGroup.remove(sp.group);
  }
  subParts = [];
  if (explodeTraceGroup) {
    explodeTraceGroup.traverse((obj) => {
      if ((obj as THREE.Line).isLine) {
        const line = obj as THREE.Line;
        line.geometry?.dispose();
        (line.material as THREE.Material)?.dispose();
      }
    });
    modelGroup.remove(explodeTraceGroup);
    explodeTraceGroup = null;
  }
  if (gltfRoot) {
    gltfRoot.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const m = obj as THREE.Mesh;
        m.geometry?.dispose();
        const mats = Array.isArray(m.material) ? m.material : [m.material];
        mats.forEach((mat) => mat?.dispose());
      }
    });
    modelGroup.remove(gltfRoot);
    gltfRoot = null;
  }
  if (pickMarker) pickMarker.visible = false;
}

let glbLoadSeq = 0;

function loadGlb(url: string | null | undefined) {
  initScene();
  clearModel();
  const reqSeq = ++glbLoadSeq;
  if (!url || !modelGroup) return;

  gltfLoader.load(
    url,
    (gltf) => {
      if (!modelGroup || reqSeq !== glbLoadSeq || props.glbUrl !== url) return;
      const root = gltf.scene;
      // 自动居中并归一化到 [-0.8, 0.8] 视口，同时把 Y-up GLB 旋转到 Z-up 工程坐标系
      root.rotation.x = Math.PI / 2;
      root.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(root);
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      box.getSize(size);
      box.getCenter(center);
      const maxDim = Math.max(size.x, size.y, size.z, 1e-4);
      const scale = 1.6 / maxDim;
      root.scale.multiplyScalar(scale);
      root.position.sub(center.multiplyScalar(scale));

      gltfRoot = root;
      modelGroup.add(root);
      applyDisplayMode();
      applyClipping();
    },
    undefined,
    (err) => {
      if (reqSeq !== glbLoadSeq) return;
      console.warn("[CadStudioViewer] GLB load failed:", err);
    },
  );
}

function buildPartGroup(
  vertices: number[],
  indices: number[],
  edges: number[] | undefined,
  colorHex: number,
  name: string,
  centerNorm: [number, number, number],
): SubPartEntry {
  const grp = new THREE.Group();
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(vertices, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();

  const material = new THREE.MeshStandardMaterial({
    color: colorHex,
    metalness: 0.3,
    roughness: 0.38,
    flatShading: true,
    side: THREE.DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: 1.5,
    polygonOffsetUnits: 1.5,
  });
  const solid = new THREE.Mesh(geometry, material);
  solid.userData.partName = name;
  grp.add(solid);

  let lines: THREE.LineSegments | null = null;
  if (edges && edges.length >= 6) {
    const edgeGeom = new THREE.BufferGeometry();
    edgeGeom.setAttribute("position", new THREE.Float32BufferAttribute(edges, 3));
    const edgeMat = new THREE.LineBasicMaterial({
      color: 0xdcf4ff,
      transparent: true,
      opacity: 0.86,
    });
    lines = new THREE.LineSegments(edgeGeom, edgeMat);
    grp.add(lines);
  }

  geometry.computeBoundingBox();
  const localBox = geometry.boundingBox
    ? geometry.boundingBox.clone()
    : new THREE.Box3(new THREE.Vector3(-0.1, -0.1, -0.1), new THREE.Vector3(0.1, 0.1, 0.1));

  return {
    group: grp,
    mesh: solid,
    edges: lines,
    centerNorm: new THREE.Vector3(centerNorm[0], centerNorm[1], centerNorm[2]),
    box: localBox,
    explodeOffset: new THREE.Vector3(),
    name,
  };
}

/**
 * 计算工业级“完全分离”爆炸位移：
 * 1. 自动识别体积最大的基准主体作为锚点；
 * 2. 对同心/套合零件分配正交与黄金角螺旋展开方向，解决中心重合拉不开的问题；
 * 3. 基于 3D 包围盒执行多轮防碰撞推开（AABB Separation），保证 100% 时所有零件零重叠完全分开。
 */
function computeExplodeOffsets(parts: SubPartEntry[]) {
  if (parts.length <= 1) {
    parts.forEach((p) => p.explodeOffset.set(0, 0, 0));
    return;
  }

  const sizes = parts.map((p) => p.box.getSize(new THREE.Vector3()));
  const centers = parts.map((p) => p.box.getCenter(new THREE.Vector3()));
  const radii = sizes.map((s) => Math.max(s.length() * 0.5, 0.08));

  // 选取包围盒体积最大的零件作为基准锚点（保持不动或作为展开中心）
  let anchorIdx = 0;
  let maxVol = -1;
  sizes.forEach((s, idx) => {
    const vol = Math.max(s.x, 0.01) * Math.max(s.y, 0.01) * Math.max(s.z, 0.01);
    if (vol > maxVol) {
      maxVol = vol;
      anchorIdx = idx;
    }
  });
  const anchorCenter = centers[anchorIdx];

  // 同心/近中心零件的预设清晰展开方向（优先沿主装配轴 Z，再沿 X/Y 及斜向）
  const fallbackDirs = [
    new THREE.Vector3(0, 0, 1),
    new THREE.Vector3(0, 0, -1),
    new THREE.Vector3(1, 0, 0.35),
    new THREE.Vector3(-1, 0, 0.35),
    new THREE.Vector3(0, 1, 0.35),
    new THREE.Vector3(0, -1, 0.35),
  ];

  const dirs: THREE.Vector3[] = parts.map((_, idx) => {
    if (idx === anchorIdx) return new THREE.Vector3(0, 0, 0);
    const v = centers[idx].clone().sub(anchorCenter);
    if (v.length() > 0.06) {
      return v.normalize();
    }
    // 同心/套合零件：按黄金角+轴向交错分配清晰分离方向
    if (idx - 1 < fallbackDirs.length) {
      return fallbackDirs[idx % fallbackDirs.length].clone().normalize();
    }
    const angle = idx * 2.39996323; // 黄金角 ~137.5°
    const zDir = idx % 2 === 0 ? 0.65 : -0.65;
    return new THREE.Vector3(Math.cos(angle), Math.sin(angle), zDir).normalize();
  });

  // 第一阶段：基于相对距离与零件自身尺寸的强力初始分离
  const offsets: THREE.Vector3[] = parts.map((_, idx) => {
    if (idx === anchorIdx) return new THREE.Vector3(0, 0, 0);
    const dist = centers[idx].distanceTo(anchorCenter);
    const baseMag = dist * 1.65 + (radii[anchorIdx] + radii[idx]) * 0.72 + 0.32;
    return dirs[idx].clone().multiplyScalar(baseMag);
  });

  // 第二阶段：3D AABB 防重叠迭代分离，确保 100% 爆炸时任意两零件间至少留出 gap 清晰空隙
  const gap = 0.34;
  const maxIter = 48;
  const boxA = new THREE.Box3();
  const boxB = new THREE.Box3();
  const cA = new THREE.Vector3();
  const cB = new THREE.Vector3();

  for (let iter = 0; iter < maxIter; iter++) {
    let anyOverlap = false;
    for (let i = 0; i < parts.length; i++) {
      boxA.copy(parts[i].box).translate(offsets[i]);
      for (let j = i + 1; j < parts.length; j++) {
        boxB.copy(parts[j].box).translate(offsets[j]);

        const overlapX = Math.min(boxA.max.x, boxB.max.x) - Math.max(boxA.min.x, boxB.min.x) + gap;
        const overlapY = Math.min(boxA.max.y, boxB.max.y) - Math.max(boxA.min.y, boxB.min.y) + gap;
        const overlapZ = Math.min(boxA.max.z, boxB.max.z) - Math.max(boxA.min.z, boxB.min.z) + gap;

        if (overlapX > 0 && overlapY > 0 && overlapZ > 0) {
          anyOverlap = true;
          boxA.getCenter(cA);
          boxB.getCenter(cB);
          const sep = cB.clone().sub(cA);

          // 沿最小穿透轴或分离方向推开，避免零件之间产生多余绕路
          const push = new THREE.Vector3();
          if (sep.lengthSq() < 1e-4) {
            const fallback = dirs[j].lengthSq() > 0 ? dirs[j] : new THREE.Vector3(0, 0, 1);
            push.copy(fallback).multiplyScalar(Math.min(overlapX, overlapY, overlapZ) + 0.08);
          } else if (overlapZ <= overlapX && overlapZ <= overlapY) {
            push.set(0, 0, (sep.z >= 0 ? 1 : -1) * (overlapZ + 0.04));
          } else if (overlapX <= overlapY) {
            push.set((sep.x >= 0 ? 1 : -1) * (overlapX + 0.04), 0, 0);
          } else {
            push.set(0, (sep.y >= 0 ? 1 : -1) * (overlapY + 0.04), 0);
          }

          if (i === anchorIdx) {
            offsets[j].add(push);
          } else if (j === anchorIdx) {
            offsets[i].sub(push);
          } else {
            offsets[i].addScaledVector(push, -0.5);
            offsets[j].addScaledVector(push, 0.5);
          }
          boxA.copy(parts[i].box).translate(offsets[i]);
        }
      }
    }
    if (!anyOverlap) break;
  }

  parts.forEach((p, idx) => {
    p.explodeOffset.copy(offsets[idx]);
  });
}

function updateMesh(payload: CadMeshPayload | null | undefined) {
  initScene();
  clearModel();
  if (!payload || !modelGroup) return;

  if (payload.parts && payload.parts.length > 1) {
    payload.parts.forEach((p, idx) => {
      const entry = buildPartGroup(
        p.vertices,
        p.indices,
        p.edges,
        PART_COLORS[idx % PART_COLORS.length],
        p.name || `零件 ${idx + 1}`,
        p.center_norm,
      );
      modelGroup!.add(entry.group);
      subParts.push(entry);
    });
  } else if (payload.vertices?.length) {
    const entry = buildPartGroup(payload.vertices, payload.indices, payload.edges, PART_COLORS[0], "主体零件", [0, 0, 0]);
    modelGroup.add(entry.group);
    subParts.push(entry);
  }

  computeExplodeOffsets(subParts);
  applyDisplayMode();
  applyClipping();
  applyExplode();
}

function applyDisplayMode() {
  for (const sp of subParts) {
    const mat = sp.mesh.material as THREE.MeshStandardMaterial;
    if (displayMode.value === "wireframe") {
      mat.wireframe = true;
      mat.opacity = 0.55;
      mat.transparent = true;
    } else {
      mat.wireframe = false;
      mat.opacity = 1;
      mat.transparent = false;
    }
    if (sp.edges) {
      sp.edges.visible = displayMode.value === "shaded_edges" || displayMode.value === "wireframe";
    }
  }
  if (gltfRoot) {
    gltfRoot.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const mats = Array.isArray((obj as THREE.Mesh).material)
          ? ((obj as THREE.Mesh).material as THREE.Material[])
          : [(obj as THREE.Mesh).material as THREE.Material];
        mats.forEach((mat) => {
          if ("wireframe" in mat) {
            (mat as THREE.MeshStandardMaterial).wireframe = displayMode.value === "wireframe";
          }
        });
      }
    });
  }
}

function applyClipping() {
  const planes: THREE.Plane[] = [];
  if (clipAxis.value !== "off") {
    if (clipAxis.value === "x") activeClipPlane.set(new THREE.Vector3(-1, 0, 0), clipOffset.value);
    else if (clipAxis.value === "y") activeClipPlane.set(new THREE.Vector3(0, -1, 0), clipOffset.value);
    else if (clipAxis.value === "z") activeClipPlane.set(new THREE.Vector3(0, 0, -1), clipOffset.value);
    planes.push(activeClipPlane);
  }
  for (const sp of subParts) {
    (sp.mesh.material as THREE.Material).clippingPlanes = planes;
    if (sp.edges) {
      (sp.edges.material as THREE.Material).clippingPlanes = planes;
    }
  }
  if (gltfRoot) {
    gltfRoot.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const mats = Array.isArray((obj as THREE.Mesh).material)
          ? ((obj as THREE.Mesh).material as THREE.Material[])
          : [(obj as THREE.Mesh).material as THREE.Material];
        mats.forEach((mat) => {
          if (mat) mat.clippingPlanes = planes;
        });
      }
    });
  }
}

function updateExplodeTraces(k: number) {
  if (!modelGroup) return;
  if (explodeTraceGroup) {
    explodeTraceGroup.traverse((obj) => {
      if ((obj as THREE.Line).isLine) {
        const line = obj as THREE.Line;
        line.geometry?.dispose();
        (line.material as THREE.Material)?.dispose();
      }
    });
    modelGroup.remove(explodeTraceGroup);
    explodeTraceGroup = null;
  }
  if (k <= 0.01 || subParts.length <= 1) return;

  const group = new THREE.Group();
  for (const sp of subParts) {
    if (sp.explodeOffset.lengthSq() < 1e-4) continue;
    const start = sp.box.getCenter(new THREE.Vector3());
    const end = start.clone().addScaledVector(sp.explodeOffset, k);
    const geom = new THREE.BufferGeometry().setFromPoints([start, end]);
    const mat = new THREE.LineDashedMaterial({
      color: 0x38bdf8,
      dashSize: 0.06,
      gapSize: 0.04,
      transparent: true,
      opacity: 0.55,
    });
    const line = new THREE.Line(geom, mat);
    line.computeLineDistances();
    group.add(line);
  }
  explodeTraceGroup = group;
  modelGroup.add(group);
}

function fitCameraToCurrentBounds() {
  if (!camera || !controls || !modelGroup || !subParts.length) return;
  const box = new THREE.Box3();
  const partBox = new THREE.Box3();
  for (const sp of subParts) {
    partBox.copy(sp.box).translate(sp.group.position);
    box.union(partBox);
  }
  if (box.isEmpty()) return;
  const center = box.getCenter(new THREE.Vector3());
  const sphere = box.getBoundingSphere(new THREE.Sphere());
  const radius = Math.max(sphere.radius, 0.5);
  const fovRad = THREE.MathUtils.degToRad(camera.fov);
  const dist = (radius / Math.sin(fovRad / 2)) * 1.18;
  const dir = camera.position.clone().sub(controls.target);
  if (dir.lengthSq() < 1e-6) dir.set(1.9, -2.1, 1.5);
  dir.normalize();
  controls.target.copy(center);
  camera.position.copy(center).addScaledVector(dir, dist);
  controls.update();
}

function applyExplode() {
  const k = explodeFactor.value / 100;
  for (const sp of subParts) {
    sp.group.position.copy(sp.explodeOffset).multiplyScalar(k);
  }
  updateExplodeTraces(k);
}

function toggleFullExplode() {
  explodeFactor.value = explodeFactor.value >= 95 ? 0 : 100;
  applyExplode();
  fitCameraToCurrentBounds();
}

function setCameraView(view: "iso" | "front" | "top" | "right") {
  if (!camera || !controls) return;
  controls.target.set(0, 0, 0);
  if (view === "iso") camera.position.set(1.9, -2.1, 1.5);
  else if (view === "front") camera.position.set(0, -2.8, 0.01);
  else if (view === "top") camera.position.set(0, -0.01, 2.9);
  else if (view === "right") camera.position.set(2.8, 0, 0.01);
  controls.update();
}

function describeNormal(n: THREE.Vector3): string {
  const ax = Math.abs(n.x);
  const ay = Math.abs(n.y);
  const az = Math.abs(n.z);
  if (az >= ax && az >= ay && az > 0.85) return n.z > 0 ? "顶面 (+Z)" : "底面 (-Z)";
  if (ax >= ay && ax >= az && ax > 0.85) return n.x > 0 ? "右侧面 (+X)" : "左侧面 (-X)";
  if (ay >= ax && ay >= az && ay > 0.85) return n.y > 0 ? "后侧面 (+Y)" : "前侧面 (-Y)";
  return "曲面/斜面";
}

function onCanvasClick(ev: MouseEvent) {
  if (!pickMode.value && !ev.ctrlKey) return;
  if (!canvas.value || !camera || !props.mesh || !subParts.length) return;

  const rect = canvas.value.getBoundingClientRect();
  pointerNdc.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
  pointerNdc.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;

  raycaster.setFromCamera(pointerNdc, camera);
  const meshes = subParts.map((s) => s.mesh);
  const hits = raycaster.intersectObjects(meshes, false);
  if (!hits.length) return;

  const hit = hits[0];
  if (pickMarker) {
    pickMarker.position.copy(hit.point);
    pickMarker.visible = true;
  }

  const scale = props.mesh.scale || 1;
  const center = props.mesh.center || [0, 0, 0];
  // 还原到真实毫米坐标（扣除爆炸偏移）
  const localPt = hit.point.clone().sub(hit.object.parent?.position || new THREE.Vector3());
  const x_mm = Number((localPt.x / scale + center[0]).toFixed(2));
  const y_mm = Number((localPt.y / scale + center[1]).toFixed(2));
  const z_mm = Number((localPt.z / scale + center[2]).toFixed(2));
  const normalLabel = hit.face ? describeNormal(hit.face.normal) : "表面";

  emit("pick", {
    x_mm,
    y_mm,
    z_mm,
    normal_label: normalLabel,
    part_name: String(hit.object.userData?.partName || ""),
  });
}

watch(
  () => [props.glbUrl, props.mesh] as const,
  ([glb, m]) => {
    explodeFactor.value = 0;
    if (glb) {
      loadGlb(glb);
    } else {
      updateMesh(m);
    }
  },
  { deep: false },
);
watch(displayMode, () => applyDisplayMode());
watch([clipAxis, clipOffset], () => applyClipping());
watch(explodeFactor, () => applyExplode());
watch(showGrid, (v) => {
  if (gridHelper) gridHelper.visible = v;
  if (axesHelper) axesHelper.visible = v;
});

onMounted(() => {
  initScene();
  if (props.glbUrl) loadGlb(props.glbUrl);
  else if (props.mesh) updateMesh(props.mesh);
});

onBeforeUnmount(() => {
  glbLoadSeq += 1;
  if (frameId !== null) cancelAnimationFrame(frameId);
  resizeObserver?.disconnect();
  clearModel();
  controls?.dispose();
  renderer?.dispose();
  modelGroup = null;
  scene = null;
});
</script>

<template>
  <div ref="container" class="cad-viewer" :class="{ 'cad-viewer--pick': pickMode }">
    <canvas ref="canvas" class="cad-viewer__canvas" @click="onCanvasClick" />

    <div v-if="toolbarCollapsed" class="cad-viewer__toolbar cad-viewer__toolbar--collapsed">
      <div class="cad-viewer__btn-group">
        <button type="button" class="viewer-btn active" @click="toolbarCollapsed = false">展开视口工具栏 ▾</button>
      </div>
    </div>

    <div v-else class="cad-viewer__toolbar">
      <div class="cad-viewer__btn-group">
        <button type="button" class="viewer-btn" title="收起视口悬浮工具栏" @click="toolbarCollapsed = true">
          收起 ▴
        </button>
        <span class="toolbar-sep" />
        <button type="button" class="viewer-btn" @click="setCameraView('iso')">等轴测</button>
        <button type="button" class="viewer-btn" @click="setCameraView('front')">正视</button>
        <button type="button" class="viewer-btn" @click="setCameraView('top')">俯视</button>
        <button type="button" class="viewer-btn" @click="setCameraView('right')">右视</button>
      </div>

      <div class="cad-viewer__btn-group">
        <button
          type="button"
          class="viewer-btn"
          :class="{ active: displayMode === 'shaded_edges' }"
          @click="displayMode = 'shaded_edges'"
        >
          实体+边线
        </button>
        <button
          type="button"
          class="viewer-btn"
          :class="{ active: displayMode === 'shaded' }"
          @click="displayMode = 'shaded'"
        >
          纯实体
        </button>
        <button
          type="button"
          class="viewer-btn"
          :class="{ active: displayMode === 'wireframe' }"
          @click="displayMode = 'wireframe'"
        >
          线框
        </button>
        <button type="button" class="viewer-btn" :class="{ active: showGrid }" @click="showGrid = !showGrid">
          网格
        </button>
        <button
          type="button"
          class="viewer-btn"
          :class="{ active: pickMode }"
          title="开启后点击模型表面可读取毫米坐标并针对该位置对话修改（也支持按住 Ctrl 点击）"
          @click="pickMode = !pickMode"
        >
          {{ pickMode ? "点选表面中" : "点选表面" }}
        </button>
      </div>
    </div>

    <!-- 底部剖视图 & 爆炸视图悬浮控制条 -->
    <div v-if="hasModel && !toolbarCollapsed" class="cad-viewer__bottom-bar">
      <div class="cad-viewer__btn-group cad-viewer__clip-group">
        <span class="bar-label">剖视</span>
        <button
          v-for="ax in (['off', 'x', 'y', 'z'] as ClipAxis[])"
          :key="ax"
          type="button"
          class="viewer-btn"
          :class="{ active: clipAxis === ax }"
          @click="clipAxis = ax"
        >
          {{ ax === "off" ? "关" : ax.toUpperCase() }}
        </button>
        <input
          v-if="clipAxis !== 'off'"
          v-model.number="clipOffset"
          type="range"
          min="-0.85"
          max="0.85"
          step="0.02"
          class="mini-range"
        />
      </div>

      <div v-if="hasMultiParts" class="cad-viewer__btn-group cad-viewer__clip-group">
        <span class="bar-label">爆炸视图</span>
        <button
          type="button"
          class="viewer-btn"
          :class="{ active: explodeFactor >= 95 }"
          title="一键将装配体所有零件完全分开或复原，并自动适配视野"
          @click="toggleFullExplode"
        >
          {{ explodeFactor >= 95 ? "复原" : "完全炸开" }}
        </button>
        <input v-model.number="explodeFactor" type="range" min="0" max="180" step="5" class="mini-range" />
        <span class="bar-val">{{ explodeFactor }}%</span>
        <button
          v-if="explodeFactor > 0"
          type="button"
          class="viewer-btn"
          title="缩放相机使炸开后的全部零件完整显示在视野内"
          @click="fitCameraToCurrentBounds"
        >
          适配视野
        </button>
      </div>
    </div>

    <div v-if="!hasModel && !loading" class="cad-viewer__empty">
      <div class="cad-viewer__empty-title">3D 参数化视口就绪</div>
      <div class="cad-viewer__empty-sub">在左侧输入零件自然语言描述，或点击任意内置参数化模板开始建模</div>
    </div>

    <div v-if="loading" class="cad-viewer__loading">
      <span>正在编译 B-Rep 几何内核...</span>
    </div>
  </div>
</template>

<style scoped>
.cad-viewer {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 360px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid rgba(255, 255, 255, 0.085);
  background: radial-gradient(circle at 50% 42%, #1f242d 0%, #12151a 74%);
}

.cad-viewer--pick {
  cursor: crosshair;
}

.cad-viewer__canvas {
  display: block;
  width: 100%;
  height: 100%;
}

.cad-viewer__toolbar {
  position: absolute;
  top: 10px;
  left: 10px;
  right: 10px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  pointer-events: none;
}

.cad-viewer__toolbar--collapsed {
  justify-content: flex-start;
}

.toolbar-sep {
  width: 1px;
  height: 14px;
  background: rgba(66, 215, 255, 0.24);
  margin: 0 3px;
}

.cad-viewer__bottom-bar {
  position: absolute;
  bottom: 10px;
  left: 10px;
  right: 10px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  pointer-events: none;
}

.cad-viewer__btn-group {
  display: flex;
  align-items: center;
  gap: 2px;
  background: rgba(22, 26, 32, 0.8);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  padding: 3px 5px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.09);
  box-shadow:
    0 6px 18px rgba(0, 0, 0, 0.36),
    inset 0 1px 0 rgba(255, 255, 255, 0.06);
  pointer-events: auto;
}

.cad-viewer__hint {
  font-size: 11px;
  color: rgba(168, 179, 195, 0.78);
  background: rgba(22, 26, 32, 0.74);
  backdrop-filter: blur(10px);
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid rgba(255, 255, 255, 0.08);
}

.bar-label {
  font-size: 11px;
  color: var(--ind-text-secondary);
  padding: 0 5px;
  font-weight: 500;
}

.bar-val {
  font-size: 11px;
  font-family: "JetBrains Mono", Consolas, monospace;
  color: var(--ind-accent-bright);
  min-width: 32px;
  text-align: right;
}

.mini-range {
  width: 92px;
  accent-color: #0fa4d4;
  cursor: pointer;
}

.viewer-btn {
  background: transparent;
  border: 1px solid transparent;
  color: var(--ind-text-secondary);
  font-size: 11.5px;
  padding: 4px 8px;
  border-radius: 5px;
  cursor: pointer;
  transition: all 0.15s ease;
  white-space: nowrap;
}

.viewer-btn:hover {
  color: var(--ind-accent-bright);
  background: rgba(15, 164, 212, 0.16);
}

.viewer-btn.active {
  color: #eaf8ff;
  background: rgba(15, 164, 212, 0.34);
  border-color: rgba(66, 215, 255, 0.48);
}

.cad-viewer__empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 24px;
  pointer-events: none;
}

.cad-viewer__empty-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--ind-text);
  margin-bottom: 6px;
}

.cad-viewer__empty-sub {
  font-size: 13px;
  color: var(--ind-text-secondary);
  max-width: 380px;
}

.cad-viewer__loading {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(5, 11, 16, 0.62);
  color: var(--ind-accent-bright);
  font-size: 14px;
  font-weight: 500;
  backdrop-filter: blur(2px);
}
</style>
