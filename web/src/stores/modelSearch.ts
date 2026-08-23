import { defineStore } from "pinia";
import { ref } from "vue";
import type { StepSearchResponse, TextSearchResponse, VisualHit } from "@/api/types";

export type QueryMode = "text" | "step" | "image";

interface StepResultState {
  data: StepSearchResponse;
  queryFileName: string;
}

interface ImageResultState {
  items: VisualHit[];
  queryImageUrl: string;
}

// 对齐 Streamlit 版 st.session_state.model_search 的语义：三种查询方式
// 各自保留最近一次结果，互不清空——切换查询方式只影响"当前展示哪一种"，
// 不影响已经产生的结果（app_pages/model_search.py 用 mode 字段判断是否
// 展示，这里同理让每种模式有自己的存储位，而不是共用一个字段互相覆盖）。
export const useModelSearchStore = defineStore("modelSearch", () => {
  const mode = ref<QueryMode>("text");
  const topK = ref(2);

  const textResult = ref<TextSearchResponse | null>(null);
  const stepResult = ref<StepResultState | null>(null);
  const imageResult = ref<ImageResultState | null>(null);

  const loading = ref(false);
  const error = ref<string | null>(null);

  function setTextResult(result: TextSearchResponse) {
    textResult.value = result;
  }

  function setStepResult(data: StepSearchResponse, queryFileName: string) {
    stepResult.value = { data, queryFileName };
  }

  function setImageResult(items: VisualHit[], queryImageUrl: string) {
    imageResult.value = { items, queryImageUrl };
  }

  return {
    mode,
    topK,
    textResult,
    stepResult,
    imageResult,
    loading,
    error,
    setTextResult,
    setStepResult,
    setImageResult,
  };
});
