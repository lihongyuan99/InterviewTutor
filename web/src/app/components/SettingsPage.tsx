import { useEffect, useMemo, useRef, useState } from "react";
import { useMatch } from "react-router";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  ChevronRight,
  Circle,
  CircleDot,
  Cpu,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Pencil,
  Plus,
  Server,
  Trash2,
} from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "./ui/sheet";
import { API_BASE_URL, extractErrorMessage } from "../../lib/api";
import {
  EVENT_LLM_SETTINGS_UPDATED,
  EVENT_OPEN_SETTINGS,
  emitAppEvent,
} from "../../lib/events";
import { KnowledgeSettingsPanel } from "./KnowledgeSettingsPanel";
import { MemorySettingsPanel } from "./MemorySettingsPanel";

type Protocol = "openai_compatible" | "anthropic" | "openai_responses";
type TutorStyle = "socratic" | "direct" | "interactive" | "custom";
type SettingsSection = "teaching" | "models" | "knowledge" | "memory";

interface ModelEntry {
  id: string;
  name: string;
}

interface ProviderConfig {
  id: string;
  name: string;
  protocol: Protocol;
  api_key: string;
  api_key_configured?: boolean;
  api_key_hint?: string;
  api_base_url: string;
  models: ModelEntry[];
  active_model: string;
  temperature: number | null;
  max_tokens: number | null;
}

interface TutorPreferences {
  style: TutorStyle;
  custom_prompt: string;
}

interface LLMSettings {
  active_provider_id: string;
  providers: ProviderConfig[];
  tutor_preferences: TutorPreferences;
  magpie_defaults_supported?: boolean;
}

interface SettingsPageProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const PROTOCOLS: Array<{
  value: Protocol;
  label: string;
  shortLabel: string;
  description: string;
  defaultUrl: string;
}> = [
  {
    value: "openai_compatible",
    label: "OpenAI Compatible",
    shortLabel: "OpenAI 兼容",
    description: "适用于 DeepSeek、硅基流动及其他 Chat Completions 兼容服务",
    defaultUrl: "https://api.openai.com/v1",
  },
  {
    value: "anthropic",
    label: "Anthropic",
    shortLabel: "Anthropic",
    description: "使用 Anthropic Messages API 调用 Claude 模型",
    defaultUrl: "https://api.anthropic.com",
  },
  {
    value: "openai_responses",
    label: "OpenAI Responses",
    shortLabel: "OpenAI Responses",
    description: "使用 OpenAI Responses API，适合新一代 OpenAI 模型",
    defaultUrl: "https://api.openai.com/v1",
  },
];

const isMagpie = (provider: ProviderConfig) => provider.id.trim().startsWith("magpie-");

const DEFAULT_TUTOR_PREFERENCES: TutorPreferences = {
  style: "socratic",
  custom_prompt: "",
};

const TUTOR_STYLES: Array<{
  value: TutorStyle;
  label: string;
  badge: string;
  description: string;
  prompt: string;
}> = [
  {
    value: "socratic",
    label: "先提示，让我答",
    badge: "引导型",
    description: "通过问题和线索，引导学习者自己推导答案",
    prompt:
      "先判断学习者已经理解到哪一步，再用循序渐进的提问和提示引导其自行发现答案；必要时给出关键线索，每轮最多提出一个核心问题。",
  },
  {
    value: "direct",
    label: "直接讲解",
    badge: "讲授型",
    description: "先给出清晰结论，再分步骤讲解概念和例子",
    prompt:
      "优先给出清晰结论，再分步骤解释关键概念、依据和例子；少用反问，除非学习者明确要求测验，否则不要用问题代替答案。",
  },
  {
    value: "interactive",
    label: "边讲边问",
    badge: "互动型",
    description: "短讲解结合小问题，持续确认学习者的理解",
    prompt:
      "先做简短讲解，再用一个小问题或选择题确认理解，根据学习者的回答继续补充或纠正；一次只推进一个知识点。",
  },
  {
    value: "custom",
    label: "自定义提示词",
    badge: "个性化",
    description: "使用你自己的教学风格提示词",
    prompt: "",
  },
];

function normalizeSettings(payload: LLMSettings): LLMSettings {
  return {
    ...payload,
    tutor_preferences: payload.tutor_preferences || DEFAULT_TUTOR_PREFERENCES,
  };
}

function protocolMeta(protocol: Protocol) {
  return PROTOCOLS.find((item) => item.value === protocol) || PROTOCOLS[0];
}

function cloneProvider(provider: ProviderConfig): ProviderConfig {
  return {
    ...provider,
    api_key: "",
    models: provider.models.map((model) => ({ ...model })),
  };
}

function createProvider(): ProviderConfig {
  const id = `custom-${Date.now().toString(36)}`;
  return {
    id,
    name: "自定义服务",
    protocol: "openai_compatible",
    api_key: "",
    api_key_configured: false,
    api_key_hint: "",
    api_base_url: "",
    models: [{ id: "", name: "" }],
    active_model: "",
    temperature: 0.7,
    max_tokens: 2000,
  };
}

export function SettingsPage({ open, onOpenChange }: SettingsPageProps) {
  const goalId = useMatch("/goals/:goalId/:section")?.params.goalId;
  const [advanced, setAdvanced] = useState(false);
  const [settings, setSettings] = useState<LLMSettings | null>(null);
  const [activeSection, setActiveSection] = useState<SettingsSection>("teaching");
  const [teachingDraft, setTeachingDraft] = useState<TutorPreferences>(
    DEFAULT_TUTOR_PREFERENCES,
  );
  const [draft, setDraft] = useState<ProviderConfig | null>(null);
  const [isNewProvider, setIsNewProvider] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [showApiKey, setShowApiKey] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requestedSectionRef = useRef<SettingsSection | null>(null);

  const activeProvider = useMemo(
    () =>
      settings?.providers.find(
        (provider) => provider.id === settings.active_provider_id,
      ) || null,
    [settings],
  );

  useEffect(() => {
    const selectRequestedSection = (event: Event) => {
      const section = (event as CustomEvent<{ section?: SettingsSection }>).detail
        ?.section;
      if (!section) return;
      requestedSectionRef.current = section;
      setActiveSection(section);
      if (section === "models" || section === "knowledge") setAdvanced(true);
    };
    window.addEventListener(EVENT_OPEN_SETTINGS, selectRequestedSection);
    return () =>
      window.removeEventListener(EVENT_OPEN_SETTINGS, selectRequestedSection);
  }, []);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setIsLoading(true);
    setError("");
    setNotice("");
    setDraft(null);
    setIsNewProvider(false);
    setActiveSection(requestedSectionRef.current || "teaching");
    setAdvanced(["models", "knowledge"].includes(requestedSectionRef.current || ""));
    setSettings(null);
    requestedSectionRef.current = null;

    fetch(`${API_BASE_URL}/settings/llm`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(await extractErrorMessage(response));
        return response.json();
      })
      .then((payload: LLMSettings) => {
        if (controller.signal.aborted) return;
        const normalized = normalizeSettings(payload);
        setSettings(normalized);
        setTeachingDraft(normalized.tutor_preferences);
      })
      .catch((loadError) => {
        if (loadError?.name !== "AbortError") {
          setError(loadError?.message || "无法读取模型配置");
        }
      })
      .finally(() => { if (!controller.signal.aborted) setIsLoading(false); });

    return () => controller.abort();
  }, [open]);

  const persistSettings = async (nextSettings: LLMSettings, message: string) => {
    setIsSaving(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${API_BASE_URL}/settings/llm`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(nextSettings),
      });
      if (!response.ok) throw new Error(await extractErrorMessage(response));
      const saved = normalizeSettings(await response.json());
      setSettings(saved);
      setTeachingDraft(saved.tutor_preferences);
      setNotice(message);
      emitAppEvent(EVENT_LLM_SETTINGS_UPDATED, saved);
      return saved;
    } catch (saveError: any) {
      setError(saveError?.message || "保存模型配置失败");
      return null;
    } finally {
      setIsSaving(false);
    }
  };

  const editProvider = (provider: ProviderConfig) => {
    setDraft(cloneProvider(provider));
    setIsNewProvider(false);
    setShowApiKey(false);
    setError("");
    setNotice("");
  };

  const addProvider = () => {
    setDraft(createProvider());
    setIsNewProvider(true);
    setShowApiKey(false);
    setError("");
    setNotice("");
  };

  const validateDraft = () => {
    if (!draft) return "没有可保存的服务";
    if (!draft.name.trim()) return "请输入服务名称";
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(draft.id.trim())) {
      return "服务 ID 只能包含字母、数字、点、下划线和连字符";
    }
    const inherit = isMagpie(draft) && settings?.magpie_defaults_supported;
    if (isMagpie(draft) && !inherit && !draft.api_base_url.trim()) {
      return "当前后端还不支持自动连接 Magpie，请先保留本机 API 地址。";
    }
    if ((draft.temperature === null || draft.max_tokens === null) && !inherit) {
      return "此服务的温度和输出上限必须填写。";
    }
    if (draft.temperature !== null && (!Number.isFinite(draft.temperature) || draft.temperature < 0 || draft.temperature > 2)) {
      return "温度请输入 0 到 2。";
    }
    if (draft.max_tokens !== null && (!Number.isInteger(draft.max_tokens) || draft.max_tokens < 1 || draft.max_tokens > 200000)) {
      return "最大输出长度要么留空（本机 Magpie），要么填 1 到 200000。";
    }
    if (draft.api_base_url.trim() && !/^https?:\/\//i.test(draft.api_base_url.trim())) {
      return "API 地址需要以 http:// 或 https:// 开头";
    }
    const validModels = draft.models.filter(
      (model) => model.id.trim() && model.name.trim(),
    );
    if (!validModels.length) return "请至少添加一个完整的模型";
    if (new Set(validModels.map((model) => model.id.trim())).size !== validModels.length) {
      return "模型 ID 不能重复";
    }
    if (isNewProvider && !draft.api_key.trim() && !inherit) return "新服务需要填写 API 密钥";
    return "";
  };

  const saveDraft = async () => {
    if (!settings || !draft) return;
    const validationError = validateDraft();
    if (validationError) {
      setError(validationError);
      return;
    }

    const models = draft.models
      .map((model) => ({ id: model.id.trim(), name: model.name.trim() }))
      .filter((model) => model.id && model.name);
    const normalized: ProviderConfig = {
      ...draft,
      id: draft.id.trim(),
      name: draft.name.trim(),
      api_base_url: draft.api_base_url.trim().replace(/\/$/, ""),
      models,
      active_model: models.some((model) => model.id === draft.active_model)
        ? draft.active_model
        : models[0].id,
    };

    const providers = isNewProvider
      ? [...settings.providers, normalized]
      : settings.providers.map((provider) =>
          provider.id === normalized.id ? normalized : provider,
        );
    const nextSettings = {
      ...settings,
      providers,
      active_provider_id: settings.active_provider_id || normalized.id,
    };
    const saved = await persistSettings(nextSettings, "模型服务已保存");
    if (saved) {
      setDraft(null);
      setIsNewProvider(false);
    }
  };

  const activateProvider = async (providerId: string) => {
    if (!settings || settings.active_provider_id === providerId) return;
    await persistSettings(
      { ...settings, active_provider_id: providerId },
      "已切换当前模型服务",
    );
  };

  const deleteProvider = async () => {
    if (!settings || !draft || isNewProvider) {
      setDraft(null);
      return;
    }
    if (settings.providers.length <= 1) {
      setError("至少需要保留一个模型服务");
      return;
    }
    if (!window.confirm(`确定删除“${draft.name}”及其密钥配置吗？`)) return;

    const providers = settings.providers.filter(
      (provider) => provider.id !== draft.id,
    );
    const activeProviderId =
      settings.active_provider_id === draft.id
        ? providers[0].id
        : settings.active_provider_id;
    const saved = await persistSettings(
      { ...settings, active_provider_id: activeProviderId, providers },
      "模型服务已删除",
    );
    if (saved) setDraft(null);
  };

  const updateDraft = <K extends keyof ProviderConfig>(
    key: K,
    value: ProviderConfig[K],
  ) => {
    setDraft((current) => (current ? { ...current, [key]: value } : current));
  };

  const updateModel = (index: number, patch: Partial<ModelEntry>) => {
    setDraft((current) => {
      if (!current) return current;
      const models = current.models.map((model, modelIndex) =>
        modelIndex === index ? { ...model, ...patch } : model,
      );
      return { ...current, models };
    });
  };

  const removeModel = (index: number) => {
    setDraft((current) => {
      if (!current || current.models.length <= 1) return current;
      const removed = current.models[index];
      const models = current.models.filter((_, modelIndex) => modelIndex !== index);
      return {
        ...current,
        models,
        active_model:
          current.active_model === removed.id ? models[0]?.id || "" : current.active_model,
      };
    });
  };

  const handleProtocolChange = (protocol: Protocol) => {
    if (!draft) return;
    const previousDefault = protocolMeta(draft.protocol).defaultUrl;
    const nextDefault = protocolMeta(protocol).defaultUrl;
    setDraft({
      ...draft,
      protocol,
      api_base_url: isMagpie(draft)
        ? draft.api_base_url
        : !draft.api_base_url || draft.api_base_url === previousDefault ? nextDefault : draft.api_base_url,
    });
  };

  const saveTeachingStyle = async () => {
    if (!settings) return;
    if (teachingDraft.style === "custom" && !teachingDraft.custom_prompt.trim()) {
      setError("请输入自定义教学提示词");
      return;
    }
    await persistSettings(
      {
        ...settings,
        tutor_preferences: {
          ...teachingDraft,
          custom_prompt: teachingDraft.custom_prompt.trim(),
        },
      },
      "教学风格已保存，下一条回复开始生效",
    );
  };

  const styleExample = {
    socratic: "先想一想：只检索相关段落时，怎么回答一个需要跨多篇文档的问题？",
    direct: "GraphRAG 先构建实体关系图，再沿关系找证据；普通 RAG 通常直接检索相关段落。",
    interactive: "GraphRAG 会把相关实体连起来。试试看：要追查一次故障影响到哪些服务，你会从哪个实体开始？",
    custom: "保存后，导师会按照你的自定义提示词回复。",
  }[teachingDraft.style];

  const magpieDraft = !!(draft && isMagpie(draft) && settings?.magpie_defaults_supported);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 p-0 sm:max-w-[760px]">
        <SheetHeader className="border-b border-gray-200 dark:border-gray-700 px-7 py-5 pr-14">
          <SheetTitle className="flex items-center gap-3 text-xl text-gray-950 dark:text-gray-100">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-50 dark:bg-indigo-900/40">
              <Cpu className="h-5 w-5 text-indigo-600 dark:text-indigo-300" />
            </span>
            <span>设置</span>
          </SheetTitle>
          <SheetDescription className="pl-[52px] text-gray-500 dark:text-gray-400">
            选择导师怎么陪练，以及会记住哪些内容。
          </SheetDescription>
        </SheetHeader>

        <div className="flex-1 overflow-y-auto bg-[#f7f8fa] dark:bg-gray-950">
          <div className="mx-auto max-w-3xl p-6">
            {!draft && (
              <nav className="mb-4 space-y-3" aria-label="设置分类">
                <div className="grid grid-cols-2 gap-1 rounded-xl border border-gray-200 bg-white p-1 dark:border-gray-700 dark:bg-gray-800">
                  {([["teaching", "陪练偏好"], ["memory", "隐私与数据"]] as const).map(([value, label]) => (
                    <button type="button" key={value} aria-current={activeSection === value ? "page" : undefined}
                      onClick={() => { setActiveSection(value); setError(""); setNotice(""); }}
                      className={`rounded-lg px-3 py-2 text-sm font-medium ${activeSection === value
                        ? "bg-gray-950 text-white dark:bg-gray-100 dark:text-gray-950"
                        : "text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-700"}`}>{label}</button>
                  ))}
                </div>
                <details open={advanced} onToggle={(event) => setAdvanced(event.currentTarget.open)}
                  className="rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700">
                  <summary className="cursor-pointer text-gray-700 dark:text-gray-200">高级设置 · 本机维护</summary>
                  <div className="flex flex-wrap gap-2 pt-2">
                    {([["models", "模型接入"], ["knowledge", "题库维护"]] as const).map(([value, label]) => (
                      <button type="button" key={value} aria-current={activeSection === value ? "page" : undefined}
                        className="rounded-md border px-2 py-1 text-sm aria-[current=page]:font-bold"
                        onClick={() => { setActiveSection(value); setError(""); setNotice(""); }}>{label}</button>
                    ))}
                  </div>
                </details>
              </nav>
            )}

            {error && activeSection !== "knowledge" && activeSection !== "memory" && (
              <div className="mb-4 flex items-start gap-2 rounded-xl border border-red-200 dark:border-red-900/40 bg-red-50 dark:bg-red-900/20 px-4 py-3 text-sm text-red-700 dark:text-red-400">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}
            {notice && activeSection !== "knowledge" && activeSection !== "memory" && (
              <div className="mb-4 flex items-center gap-2 rounded-xl border border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-900/20 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-400">
                <Check className="h-4 w-4" />
                <span>{notice}</span>
              </div>
            )}

            {activeSection === "memory" && !draft ? (
              <MemorySettingsPanel key={goalId ?? "global"} active={open && activeSection === "memory"} goalId={goalId}
                onNavigate={() => onOpenChange(false)} />
            ) : activeSection === "knowledge" && !draft ? (
              <KnowledgeSettingsPanel active={open && activeSection === "knowledge"} />
            ) : isLoading ? (
              <div className="flex min-h-72 items-center justify-center text-gray-500">
                <Loader2 className="mr-2 h-5 w-5 animate-spin" />
                正在读取配置…
              </div>
            ) : draft ? (
              <div>
                <div className="mb-5 flex items-center justify-between">
                  <button
                    type="button"
                    onClick={() => {
                      setDraft(null);
                      setError("");
                    }}
                    className="flex items-center gap-2 text-sm text-gray-600 transition-colors hover:text-gray-950"
                  >
                    <ArrowLeft className="h-4 w-4" />
                    返回模型服务
                  </button>
                  {!isNewProvider && (
                    <button
                      type="button"
                      onClick={deleteProvider}
                      disabled={isSaving}
                      className="flex items-center gap-1.5 text-sm text-red-500 transition-colors hover:text-red-700 disabled:opacity-50"
                    >
                      <Trash2 className="h-4 w-4" />
                      删除服务
                    </button>
                  )}
                </div>

                <form
                  autoComplete="off"
                  onSubmit={(event) => {
                    event.preventDefault();
                    saveDraft();
                  }}
                  className="rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-6 shadow-sm"
                >
                  <div className="mb-6 flex items-center gap-3">
                    <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-gray-950 text-white">
                      <Server className="h-5 w-5" />
                    </span>
                    <div>
                      <h2 className="text-lg font-semibold text-gray-950 dark:text-gray-100">
                        {isNewProvider ? "添加模型服务" : `编辑 ${draft.name}`}
                      </h2>
                      <p className="text-sm text-gray-500 dark:text-gray-400">密钥只保存在本机后端配置中</p>
                    </div>
                  </div>

                  <div className="space-y-6 rounded-2xl bg-gray-50 dark:bg-gray-900/50 p-5">
                    <div className="grid gap-4 sm:grid-cols-2">
                      <Field label="服务名称">
                        <input
                          value={draft.name}
                          autoComplete="organization"
                          onChange={(event) => updateDraft("name", event.target.value)}
                          placeholder="例如 DeepSeek"
                          className="settings-input"
                        />
                      </Field>
                      <Field label="服务 ID" hint="保存后建议保持不变">
                        <input
                          value={draft.id}
                          autoComplete="off"
                          onChange={(event) => updateDraft("id", event.target.value)}
                          disabled={!isNewProvider}
                          placeholder="deepseek-official"
                          className="settings-input disabled:cursor-not-allowed disabled:bg-gray-100 disabled:text-gray-500 dark:disabled:bg-gray-700 dark:disabled:text-gray-500"
                        />
                      </Field>
                    </div>

                    <div>
                      <label className="mb-2 block text-sm font-medium text-gray-700 dark:text-gray-200">调用协议</label>
                      <div className="grid gap-2 sm:grid-cols-3">
                        {PROTOCOLS.map((protocol) => {
                          const selected = draft.protocol === protocol.value;
                          return (
                            <button
                              key={protocol.value}
                              type="button"
                              onClick={() => handleProtocolChange(protocol.value)}
                              className={`rounded-xl border px-3 py-3 text-left transition-all ${
                                selected
                                  ? "border-gray-950 bg-gray-950 text-white shadow-sm"
                                  : "border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-200 hover:border-gray-300"
                              }`}
                            >
                              <span className="block text-sm font-semibold">{protocol.shortLabel}</span>
                              <span
                                className={`mt-1 block text-[11px] leading-4 ${
                                  selected ? "text-gray-300" : "text-gray-500"
                                }`}
                              >
                                {protocol.value === "openai_compatible"
                                  ? "Chat Completions"
                                  : protocol.value === "anthropic"
                                    ? "Messages API"
                                    : "Responses API"}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                      <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
                        {protocolMeta(draft.protocol).description}
                      </p>
                    </div>

                    <Field label="API 密钥" inputId="model-provider-key">
                      <div className="relative">
                        <KeyRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
                        <input
                          id="model-provider-key"
                          type={showApiKey ? "text" : "password"}
                          value={draft.api_key}
                          onChange={(event) => updateDraft("api_key", event.target.value)}
                          placeholder={
                            draft.api_key_configured
                              ? `已保存 ${draft.api_key_hint || "••••"}，留空则不修改`
                              : magpieDraft ? "可留空，使用本机应用标识" : "输入 API 密钥"
                          }
                          autoComplete="new-password"
                          className="settings-input px-10"
                        />
                        <button
                          type="button"
                          onClick={() => setShowApiKey((visible) => !visible)}
                          className="absolute right-3 top-1/2 -translate-y-1/2 rounded-md p-1 text-gray-400 dark:text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-700 hover:text-gray-700 dark:hover:text-gray-200"
                          aria-label={showApiKey ? "隐藏密钥" : "显示密钥"}
                        >
                          {showApiKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                        </button>
                      </div>
                    </Field>

                    <div className="border-t border-gray-200 dark:border-gray-700 pt-5">
                      <div className="mb-4 flex flex-wrap items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-200">
                        <ChevronRight className="h-4 w-4 rotate-90" />
                        自定义设置
                        {magpieDraft && <button type="button" className="ml-auto rounded-md border px-2 py-1 text-xs font-medium"
                          onClick={() => setDraft((current) => current ? { ...current, api_base_url: "", temperature: null, max_tokens: null } : current)}>
                          使用 Magpie 默认
                        </button>}
                      </div>
                      <Field label="API 地址" inputId="model-provider-url"
                        hint={magpieDraft ? "留空自动连接本机，不走远程" : "可填写代理或兼容服务地址"}>
                        <input
                          id="model-provider-url"
                          value={draft.api_base_url}
                          autoComplete="url"
                          onChange={(event) => updateDraft("api_base_url", event.target.value)}
                          placeholder={magpieDraft ? "自动发现本机 Magpie" : protocolMeta(draft.protocol).defaultUrl}
                          className="settings-input font-mono text-sm"
                        />
                      </Field>
                      <div className="mt-4 grid gap-4 sm:grid-cols-2">
                        <Field label="温度（Temperature）" inputId="model-provider-temperature">
                          <input
                            id="model-provider-temperature"
                            type="number"
                            min="0"
                            max="2"
                            step="any"
                            value={draft.temperature ?? ""}
                            placeholder={magpieDraft ? "留空跟随 Magpie" : undefined}
                            onChange={(event) =>
                              updateDraft("temperature", event.target.value === "" ? null : Number(event.target.value))
                            }
                            className="settings-input"
                          />
                        </Field>
                        <Field label="最大输出长度" inputId="model-provider-max-tokens">
                          <input
                            id="model-provider-max-tokens"
                            type="number"
                            min="1"
                            max="200000"
                            value={draft.max_tokens ?? ""}
                            placeholder={magpieDraft ? (draft.protocol === "anthropic" ? "留空使用项目预算" : "留空跟随服务") : undefined}
                            onChange={(event) =>
                              updateDraft("max_tokens", event.target.value === "" ? null : Number(event.target.value))
                            }
                            className="settings-input"
                          />
                        </Field>
                      </div>
                      {magpieDraft && <p className="mt-2 text-xs leading-5 text-gray-500 dark:text-gray-400">
                        温度留空时不发送该参数，0 仍是显式设置。
                        {draft.protocol === "anthropic"
                          ? " Anthropic 生成请求需要正的长度上限：留空仍按任务预算，一般请求兜底为 2000 token。"
                          : " 输出长度留空且没有单独的任务上限时，由服务决定。"}
                      </p>}
                    </div>

                    <div className="border-t border-gray-200 dark:border-gray-700 pt-5">
                      <div className="mb-1 flex items-center justify-between">
                        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-200">模型目录</h3>
                        <span className="text-xs text-gray-400 dark:text-gray-500">点击圆点设为此服务的默认模型，保存后生效</span>
                      </div>
                      <p className="mb-3 text-xs text-gray-500 dark:text-gray-400">左侧填写 API 模型 ID，右侧填写界面显示名称</p>

                      <div className="space-y-2">
                        {draft.models.map((model, index) => {
                          const selected =
                            Boolean(model.id) && draft.active_model === model.id;
                          return (
                            <div
                              key={index}
                              className={`grid grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)_36px_36px] gap-2 rounded-xl border p-2 ${
                                selected
                                  ? "border-indigo-200 dark:border-indigo-700 bg-indigo-50/60 dark:bg-indigo-900/30"
                                  : "border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800"
                              }`}
                            >
                              <input
                                value={model.id}
                                autoComplete="off"
                                onChange={(event) => {
                                  const previousId = model.id;
                                  const nextId = event.target.value;
                                  updateModel(index, { id: nextId });
                                  if (draft.active_model === previousId) {
                                    updateDraft("active_model", nextId);
                                  }
                                }}
                                placeholder="model-id"
                                className="min-w-0 rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 dark:focus:ring-indigo-900/40"
                              />
                              <input
                                value={model.name}
                                autoComplete="off"
                                onChange={(event) =>
                                  updateModel(index, { name: event.target.value })
                                }
                                placeholder="显示名称"
                                className="min-w-0 rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100 dark:focus:ring-indigo-900/40"
                              />
                              <button
                                type="button"
                                onClick={() => model.id && updateDraft("active_model", model.id)}
                                disabled={!model.id}
                                className="flex items-center justify-center rounded-lg text-gray-400 dark:text-gray-500 transition-colors hover:bg-gray-100 dark:hover:bg-gray-700 hover:text-indigo-600 disabled:opacity-30"
                                aria-label="设为默认模型"
                              >
                                {selected ? (
                                  <Check className="h-5 w-5 text-indigo-600" />
                                ) : (
                                  <Circle className="h-4 w-4" />
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => removeModel(index)}
                                disabled={draft.models.length <= 1}
                                className="flex items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-red-50 hover:text-red-500 disabled:opacity-25"
                                aria-label="删除模型"
                              >
                                <Trash2 className="h-4 w-4" />
                              </button>
                            </div>
                          );
                        })}
                      </div>

                      <button
                        type="button"
                        onClick={() =>
                          updateDraft("models", [...draft.models, { id: "", name: "" }])
                        }
                        className="mt-3 flex items-center gap-1.5 rounded-full border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3.5 py-2 text-sm text-gray-700 dark:text-gray-200 transition-colors hover:border-gray-400 hover:bg-gray-50 dark:hover:bg-gray-700"
                      >
                        <Plus className="h-4 w-4" />
                        添加模型
                      </button>
                    </div>
                  </div>

                  <div className="mt-6 flex justify-end gap-3">
                    <button
                      type="button"
                      onClick={() => setDraft(null)}
                      disabled={isSaving}
                      className="rounded-full border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-5 py-2.5 text-sm text-gray-700 dark:text-gray-200 transition-colors hover:bg-gray-50 dark:hover:bg-gray-700 disabled:opacity-50"
                    >
                      取消
                    </button>
                    <button
                      type="submit"
                      disabled={isSaving}
                      className="flex min-w-24 items-center justify-center gap-2 rounded-full bg-gray-950 px-5 py-2.5 text-sm text-white transition-colors hover:bg-gray-800 disabled:opacity-50"
                    >
                      {isSaving && <Loader2 className="h-4 w-4 animate-spin" />}
                      保存
                    </button>
                  </div>
                </form>
              </div>
            ) : settings && activeSection === "teaching" ? (
              <div>
                <div className="mb-5">
                  <h2 className="text-base font-semibold text-gray-950 dark:text-gray-100">陪练方式</h2>
                  <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">适用于各岗位的导师对话，不会修改评分标准。</p>
                </div>

                <div className="rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-6 shadow-sm">
                  <div className="mb-5 flex items-start gap-3">
                    <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-violet-50 dark:bg-violet-900/40 text-lg font-semibold text-violet-600 dark:text-violet-300">
                      AI
                    </span>
                    <div>
                      <h3 className="font-semibold text-gray-950 dark:text-gray-100">导师怎么回复你？</h3>
                      <p className="mt-1 text-sm leading-5 text-gray-500 dark:text-gray-400">
                        选一种回复方式，下一次导师对话生效。
                      </p>
                    </div>
                  </div>

                  <div className="grid gap-2">
                    {TUTOR_STYLES.filter((style) => style.value !== "custom").map((style) => {
                      const selected = teachingDraft.style === style.value;
                      return (
                        <button
                          key={style.value}
                          type="button"
                          aria-pressed={selected}
                          onClick={() => {
                            setTeachingDraft((current) => ({
                              ...current,
                              style: style.value,
                            }));
                            setError("");
                            setNotice("");
                          }}
                          className={`rounded-xl border p-4 text-left transition-all ${
                            selected
                              ? "border-violet-400 dark:border-violet-600 bg-violet-50 dark:bg-violet-900/30 ring-2 ring-violet-100 dark:ring-violet-900/40"
                              : "border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 hover:border-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700"
                          }`}
                        >
                          <span className="flex items-center justify-between gap-3">
                            <span className="font-medium text-gray-950 dark:text-gray-100">{style.label}</span>
                            <span
                              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                                selected
                                  ? "bg-violet-100 dark:bg-violet-900/40 text-violet-700 dark:text-violet-300"
                                  : "bg-gray-100 dark:bg-gray-700 text-gray-500 dark:text-gray-400"
                              }`}
                            >
                              {style.badge}
                            </span>
                          </span>
                          <span className="mt-2 block text-xs leading-5 text-gray-500 dark:text-gray-400">
                            {style.description}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  <details className="mt-5 rounded-lg border p-3">
                    <summary className="cursor-pointer text-sm">高级：自定义提示词{teachingDraft.style === "custom" ? "（已选择）" : ""}</summary>
                    <button className="my-2 rounded-md border px-2 py-1 text-sm" type="button"
                      aria-pressed={teachingDraft.style === "custom"}
                      onClick={() => setTeachingDraft((current) => ({ ...current, style: "custom" }))}>
                      使用自定义提示词
                    </button>
                    {teachingDraft.style === "custom" && (
                      <Field
                        label="自定义教学提示词"
                        hint={`${teachingDraft.custom_prompt.length}/4000`}
                      >
                        <textarea
                          value={teachingDraft.custom_prompt}
                          maxLength={4000}
                          onChange={(event) =>
                            setTeachingDraft((current) => ({
                              ...current,
                              custom_prompt: event.target.value,
                            }))
                          }
                          placeholder="例如：你是一位耐心的编程导师。先用生活化比喻解释概念，再给一个可运行的小例子，最后邀请我动手修改其中一处。"
                          className="settings-input min-h-32 resize-y py-3 leading-6"
                        />
                      </Field>
                    )}
                  </details>

                  <div className="mt-5 rounded-xl border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900/50 p-4">
                    <div className="mb-2 flex items-center justify-between gap-3">
                      <span className="text-sm font-medium text-gray-700 dark:text-gray-200">同一题看看区别：什么是 GraphRAG？</span>
                      <span className="text-xs text-gray-400 dark:text-gray-500">保存后应用于新回复</span>
                    </div>
                    <p className="text-sm leading-6 text-gray-600 dark:text-gray-300">
                      {styleExample}
                    </p>
                  </div>

                  <div className="mt-6 flex items-center justify-between gap-4 border-t border-gray-100 dark:border-gray-700 pt-5">
                    <p className="text-xs leading-5 text-gray-500 dark:text-gray-400">
                      当前已保存：
                      {TUTOR_STYLES.find(
                        (style) => style.value === settings.tutor_preferences.style,
                      )?.label || "先提示，让我答"}
                    </p>
                    <button
                      type="button"
                      onClick={saveTeachingStyle}
                      disabled={isSaving}
                      className="flex min-w-28 items-center justify-center gap-2 rounded-full bg-gray-950 px-5 py-2.5 text-sm text-white transition-colors hover:bg-gray-800 disabled:opacity-50"
                    >
                      {isSaving && <Loader2 className="h-4 w-4 animate-spin" />}
                      保存陪练方式
                    </button>
                  </div>
                </div>
              </div>
            ) : settings ? (
              <div>
                <div className="mb-5 flex items-end justify-between">
                  <div>
                    <h2 className="text-base font-semibold text-gray-950 dark:text-gray-100">模型服务</h2>
                    <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">这里改的是项目全局默认。聊天输入框里的选择不会覆盖这里。</p>
                  </div>
                  <button
                    type="button"
                    onClick={addProvider}
                    className="flex items-center gap-1.5 rounded-full border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3.5 py-2 text-sm text-gray-700 dark:text-gray-200 shadow-sm transition-colors hover:border-gray-400 hover:bg-gray-50 dark:hover:bg-gray-700"
                  >
                    <Plus className="h-4 w-4" />
                    添加服务
                  </button>
                </div>

                <div className="space-y-3">
                  {settings.providers.map((provider) => {
                    const isActive = provider.id === settings.active_provider_id;
                    const selectedModel =
                      provider.models.find((model) => model.id === provider.active_model) ||
                      provider.models[0];
                    return (
                      <div
                        key={provider.id}
                        className={`rounded-2xl border bg-white dark:bg-gray-800 p-5 shadow-sm transition-all ${
                          isActive
                            ? "border-indigo-300 dark:border-indigo-600 ring-2 ring-indigo-100 dark:ring-indigo-900/40"
                            : "border-gray-200 dark:border-gray-700 hover:border-gray-300"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-4">
                          <div className="flex min-w-0 items-start gap-3">
                            <span
                              className={`mt-0.5 flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${
                                isActive
                                  ? "bg-indigo-600 text-white"
                                  : "bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300"
                              }`}
                            >
                              <Server className="h-5 w-5" />
                            </span>
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <h3 className="truncate font-semibold text-gray-950 dark:text-gray-100">{provider.name}</h3>
                                <span
                                  className={`h-2 w-2 rounded-full ${
                                    provider.api_key_configured || (isMagpie(provider) && settings.magpie_defaults_supported) ? "bg-emerald-500" : "bg-red-500"
                                  }`}
                                  title={
                                    provider.api_key_configured ? "已录入密钥，连接未验证" :
                                      isMagpie(provider) && settings.magpie_defaults_supported ? "本机 Magpie 应用标识，连接未验证" : "未配置密钥"
                                  }
                                />
                                {isActive && (
                                  <span className="rounded-full bg-indigo-50 dark:bg-indigo-900/40 px-2 py-0.5 text-[11px] font-medium text-indigo-700 dark:text-indigo-300">
                                    当前使用
                                  </span>
                                )}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
                                <span>{provider.id}</span>
                                <span>·</span>
                                <span>{protocolMeta(provider.protocol).label}</span>
                              </div>
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => editProvider(provider)}
                            className="flex shrink-0 items-center gap-1.5 rounded-full border border-gray-200 dark:border-gray-600 px-3 py-1.5 text-sm text-gray-700 dark:text-gray-200 transition-colors hover:border-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700"
                          >
                            <Pencil className="h-3.5 w-3.5" />
                            编辑
                          </button>
                        </div>

                        <div className="mt-4 grid gap-3 rounded-xl bg-gray-50 dark:bg-gray-900/50 p-4 sm:grid-cols-2">
                          <div>
                            <span className="block text-xs text-gray-500 dark:text-gray-400">默认模型</span>
                            <span className="mt-1 block truncate text-sm font-medium text-gray-900 dark:text-gray-100">
                              {selectedModel?.name || provider.active_model}
                            </span>
                            <span className="mt-0.5 block truncate font-mono text-xs text-gray-500 dark:text-gray-400">
                              {provider.active_model}
                            </span>
                          </div>
                          <div>
                            <span className="block text-xs text-gray-500 dark:text-gray-400">API 地址</span>
                            <span className="mt-1 block truncate font-mono text-xs text-gray-700 dark:text-gray-300">
                              {provider.api_base_url || (isMagpie(provider) && settings.magpie_defaults_supported
                                ? "自动发现本机 Magpie" : protocolMeta(provider.protocol).defaultUrl)}
                            </span>
                            <span className="mt-1 block text-xs text-gray-500 dark:text-gray-400">
                              {provider.models.length} 个模型 · {provider.temperature === null ? "温度跟随 Magpie" : `T ${provider.temperature}`}
                            </span>
                          </div>
                        </div>

                        {!isActive && (
                          <div className="mt-4 flex justify-end">
                            <button
                              type="button"
                              onClick={() => activateProvider(provider.id)}
                              disabled={isSaving || (!provider.api_key_configured && !(isMagpie(provider) && settings.magpie_defaults_supported))}
                              className="flex items-center gap-1.5 text-sm font-medium text-indigo-600 transition-colors hover:text-indigo-800 disabled:cursor-not-allowed disabled:text-gray-400"
                            >
                              设为全局默认服务
                              <ChevronRight className="h-4 w-4" />
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {activeProvider && !activeProvider.api_key_configured && !(isMagpie(activeProvider) && settings.magpie_defaults_supported) && (
                  <div className="mt-4 flex gap-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/30 p-4 text-sm text-amber-800 dark:text-amber-300">
                    <KeyRound className="mt-0.5 h-4 w-4 shrink-0" />
                    <p>
                      当前服务缺少 API 密钥。请编辑配置后再试；已填密钥不代表连接已验证。
                    </p>
                  </div>
                )}

                <div className="mt-6 rounded-xl border border-dashed border-gray-300 dark:border-gray-600 bg-white/60 dark:bg-gray-800/60 p-4">
                  <div className="flex gap-3">
                    <CircleDot className="mt-0.5 h-4 w-4 shrink-0 text-gray-500 dark:text-gray-400" />
                    <div className="text-xs leading-5 text-gray-500 dark:text-gray-400">
                      <p className="font-medium text-gray-700 dark:text-gray-200">协议说明</p>
                      <p className="mt-1">
                        OpenAI Compatible 对应 Chat Completions；Anthropic 对应 Messages API；OpenAI
                        Responses 会强制通过 Responses API 发起请求。
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div className="flex min-h-72 flex-col items-center justify-center text-center">
                <AlertCircle className="mb-3 h-8 w-8 text-gray-300 dark:text-gray-600" />
                <p className="text-sm text-gray-500 dark:text-gray-400">暂无可用配置</p>
              </div>
            )}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

function Field({
  label,
  hint,
  inputId,
  children,
}: {
  label: string;
  hint?: string;
  inputId?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-3">
        <label htmlFor={inputId} className="text-sm font-medium text-gray-700 dark:text-gray-200">{label}</label>
        {hint && <span className="text-xs text-gray-400 dark:text-gray-500">{hint}</span>}
      </div>
      {children}
    </div>
  );
}
