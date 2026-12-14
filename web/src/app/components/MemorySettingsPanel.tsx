import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { Loader2 } from "lucide-react";
import { API_BASE_URL, extractErrorMessage } from "../../lib/api";

type Item = {
  id: string;
  scope: "goal" | "shared" | "legacy";
  label: string;
  text: string;
  recorded_at: string;
};
type Personalization = { enabled: boolean; items: Item[] };

const card = "rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 p-5";
const quiet = "text-sm leading-6 text-gray-600 dark:text-gray-300";
const link = "rounded-lg px-2 py-1 text-sm underline decoration-gray-400 underline-offset-4";
const action = "rounded-lg border border-gray-300 dark:border-gray-600 px-3 py-1.5 text-sm font-medium disabled:opacity-50";

async function memoryRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API_BASE_URL + "/memory" + path, init);
  if (response.status === 404 && path.startsWith("/personalization") && path !== "/personalization") {
    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) throw new Error("本机服务还未载入新的隐私设置。请稍后重试。");
  }
  if (!response.ok) throw new Error(await extractErrorMessage(response));
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("本机服务还未载入新的隐私设置。请稍后重试。");
  }
  return response.json();
}

export function MemorySettingsPanel({
  active, goalId, onNavigate,
}: { active: boolean; goalId?: string; onNavigate?: () => void }) {
  const [data, setData] = useState<Personalization>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<Item | "goal">();
  const query = goalId ? "?task_id=" + encodeURIComponent(goalId) : "";
  const scopeRef = useRef(query);
  scopeRef.current = query;

  const reload = useCallback(async (signal?: AbortSignal) => {
    const result = await memoryRequest<Personalization>("/personalization" + query, { signal });
    if (!signal?.aborted && scopeRef.current === query) setData(result);
  }, [query]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setData(undefined);
    setError("");
    setNotice("");
    setSearch("");
    setConfirmation(undefined);
    void reload(controller.signal).catch((failure) => {
      if (!controller.signal.aborted) setError(failure.message || "无法读取个性化设置。");
    });
    return () => controller.abort();
  }, [active, reload]);

  const mutate = async (callback: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await callback();
    } catch (failure) {
      if (scopeRef.current === query) setError(failure instanceof Error ? failure.message : "未完成，请重试。");
    } finally {
      setBusy(false);
    }
  };
  const toggle = () => data && mutate(async () => {
    const next = await memoryRequest<{ enabled: boolean }>("/personalization", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: !data.enabled }),
    });
    if (scopeRef.current !== query) return;
    setData((current) => current ? { ...current, enabled: next.enabled } : current);
    setNotice(next.enabled ? "已恢复个性化。" : "已暂停个性化，已有数据未删除。");
  });
  const forget = () => confirmation && mutate(async () => {
    const goal = confirmation === "goal";
    if (goal && !goalId) return;
    const path = goal
      ? "/personalization/goals/" + encodeURIComponent(goalId!)
      : "/personalization/items/" + encodeURIComponent(confirmation.id) + query;
    await memoryRequest(path, { method: "DELETE" });
    if (scopeRef.current !== query) return;
    setConfirmation(undefined);
    setNotice(goal ? "已清除该岗位的画像与跨聊天索引。原始记录仍在。" : "已移除这条记忆。原始记录仍在。");
    await reload();
  });

  const filters = search.trim().toLocaleLowerCase();
  const visible = (data?.items ?? []).filter((item) => !filters || (item.text + " " + item.label).toLocaleLowerCase().includes(filters));
  const moment = (ts: string) => {
    if (!ts) return "日期不详";
    const date = new Date(ts);
    return Number.isNaN(date.valueOf()) ? "日期不详" : date.toLocaleDateString("zh-CN");
  };
  const list = (items: Item[]) => items.length ? (
    <ul className="divide-y divide-gray-200 dark:divide-gray-700">
      {items.map((item) => (
        <li key={item.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
          <div className="min-w-0">
            <div className="break-words text-sm"><strong>{item.label}</strong>：{item.text}</div>
            <p className={quiet}>{moment(item.recorded_at)} · {item.scope === "legacy" ? "旧版记录" : "从导师对话提取"}</p>
          </div>
          <button type="button" aria-label={`忘记：${item.text}`} className={action}
            disabled={busy || !!confirmation} onClick={() => setConfirmation(item)}>忘记</button>
        </li>
      ))}
    </ul>
  ) : <p className={quiet}>{filters ? "没有匹配的记录。" : "暂无记录。"}</p>;

  return (
    <div className="space-y-4">
      {error && <div className="flex flex-wrap items-center gap-2">
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p>
        {!data && <button type="button" className={action} disabled={busy}
          onClick={() => void mutate(() => reload())}>重试</button>}
      </div>}
      {notice && <p role="status" className="text-sm text-emerald-800 dark:text-emerald-300">{notice}</p>}
      <section className={card}>
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 className="font-semibold">跨聊天个性化</h2>
            <p className={quiet}>暂停后，导师不会更新学习画像、召回旧聊天，或自动保存结束笔记；不会补录暂停期间的问答。</p>
          </div>
          {data && <button type="button" role="switch" aria-label="跨聊天个性化" aria-checked={data.enabled}
            disabled={busy} className={action + " shrink-0 whitespace-nowrap"} onClick={() => void toggle()}>
            {data.enabled ? "启用中" : "已暂停"}
          </button>}
        </div>
        <p className={quiet}>适用于所有岗位。原聊天、当前聊天上下文和手写笔记仍保留。暂停不等于禁用在线模型。</p>
      </section>

      {data ? <section className={card}>
        <h2 className="font-semibold">导师记下的内容</h2>
        <p className={quiet}>这是可供导师参考的记忆，不代表某次回复实际引用过。熟练度和成绩仍以训练报告为准。</p>
        <label className="my-3 block text-sm">搜索记忆
          <input className="settings-input mt-1" value={search} onChange={(event) => setSearch(event.target.value)}
            placeholder="例如：过拟合" type="search" />
        </label>
        {goalId ? <>
          <h3 className="text-sm font-semibold">当前岗位</h3>
          {list(visible.filter((item) => item.scope === "goal"))}
          <button type="button" className={action} disabled={busy || !!confirmation} onClick={() => setConfirmation("goal")}>
            忘记当前岗位的画像和历史召回
          </button>
        </> : <p className={quiet}>从任一岗位打开设置，可管理该岗位的记忆。</p>}
        <details className="mt-4 border-t border-gray-200 pt-3 dark:border-gray-700">
          <summary className="cursor-pointer text-sm font-medium">
            通用陪练偏好（{visible.filter((item) => item.scope === "shared").length}）
          </summary>
          {list(visible.filter((item) => item.scope === "shared"))}
        </details>
        <details className="mt-3 border-t border-gray-200 pt-3 dark:border-gray-700">
          <summary className="cursor-pointer text-sm font-medium">
            未归档的旧版记录（{visible.filter((item) => item.scope === "legacy").length}）
          </summary>
          <p className={quiet}>这些记录没有关联岗位，不用于当前岗位的个性化。</p>
          {list(visible.filter((item) => item.scope === "legacy"))}
        </details>

        {confirmation && <div className="mt-4 rounded-xl border border-amber-300 p-3 dark:border-amber-800">
          <p className="text-sm font-semibold">{confirmation === "goal" ? "忘记此岗位的个性化记忆？" : `忘记「${confirmation.text}」？`}</p>
          <p className={quiet}>{confirmation === "goal"
            ? "仅删除此岗位的画像与跨聊天索引。保留通用偏好、原聊天、手写笔记、简历、材料和报告；当前聊天仍延续上下文。"
            : "只移除这条画像或偏好及其重复项。原聊天及历史召回不变，训练成绩不受影响。"}
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" className={action} disabled={busy} onClick={() => setConfirmation(undefined)}>取消</button>
            <button type="button" className={action + " text-red-700 dark:text-red-300"} disabled={busy}
              onClick={() => void forget()}>确认忘记</button>
          </div>
        </div>}
      </section> : !error && <p role="status" className={quiet}><Loader2 className="mr-2 inline h-4 w-4 animate-spin" />正在读取隐私设置…</p>}

      <section className={card}>
        <h2 className="font-semibold">我的资料和记录</h2>
        <p className={quiet}>原始资料不属于个性化记忆。简历与岗位材料在各自页面管理；在线增强发送前可预览资料摘录。</p>
        {goalId && <div className="mt-2 flex flex-wrap gap-2">
          <Link className={link} onClick={onNavigate} to={`/goals/${goalId}/notes`}>手写笔记</Link>
          <Link className={link} onClick={onNavigate} to={`/goals/${goalId}/tutor`}>对话记录</Link>
          <Link className={link} onClick={onNavigate} to={`/goals/${goalId}/resume`}>简历</Link>
          <Link className={link} onClick={onNavigate} to={`/goals/${goalId}/workspace`}>岗位材料</Link>
        </div>}
      </section>
    </div>
  );
}
