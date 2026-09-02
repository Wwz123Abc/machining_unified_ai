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

interface ClarificationState {
  originalQuery: string;
  question: string;
  nlEnabled: boolean;
}

// 对齐 Streamlit 版 st.session_state.model_search 的语义：三种查询方式
// 各自保留最近一次结果，互不清空——切换查询方式只影响"当前展示哪一种"，
// 不影响已经产生的结果（app_pages/model_search.py 用 mode 字段判断是否
// 展示，这里同理让每种模式有自己的存储位，而不是共用一个字段互相覆盖）。
export const useModelSearchStore = defineStore("modelSearch", () => {
  const mode = ref<QueryMode>("text");
  const topK = ref(2);

  const textResult = ref<TextSearchResponse | null>(null);
  // 反馈闭环（D5）需要"这次提交的是什么查询"，与 textResult 分开存一份——
  // 追问补充后重新检索会覆盖 textResult，但反馈按钮要展示的是原始问题。
  const textQuery = ref("");
  const stepResult = ref<StepResultState | null>(null);
  const imageResult = ref<ImageResultState | null>(null);
  // N4 追问：与 textResult 分开存放（对齐 Streamlit 版 nl_clarification
  // 独立于 model_search 的 session_state 字段）——一次追问悬挂时，
  // textResult 应该保持上一轮的展示，不能被一个"没有 hybrid 数据"的
  // 半成品响应覆盖掉。
  const clarification = ref<ClarificationState | null>(null);

  const loading = ref(false);
  const error = ref<string | null>(null);

  function setTextResult(result: TextSearchResponse, query?: string) {
    textResult.value = result;
    if (query !== undefined) textQuery.value = query;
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
    textQuery,
    stepResult,
    imageResult,
    clarification,
    loading,
    error,
    setTextResult,
    setStepResult,
    setImageResult,
  };
});
