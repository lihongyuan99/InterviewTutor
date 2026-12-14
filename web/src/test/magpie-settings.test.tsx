import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { SettingsPage } from "../app/components/SettingsPage";

const flash = "workbuddy/deepseek-v4.1-flash";
const provider = {
  id: "magpie-fixture", name: "本机工作台", protocol: "anthropic", api_key: "", api_key_configured: true,
  api_key_hint: "••••", api_base_url: "http://127.0.0.1:3425", temperature: 0.7, max_tokens: 4096,
  active_model: flash, models: [{ id: flash, name: "Flash" }],
};
const payload = { active_provider_id: provider.id, providers: [provider], tutor_preferences: { style: "socratic", custom_prompt: "" } };
afterEach(() => vi.unstubAllGlobals());

async function openProvider(supported: boolean) {
  const saves: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_request, options: RequestInit = {}) => {
    if (options.method === "PUT") saves.push(JSON.parse(String(options.body)));
    return new Response(JSON.stringify({
      ...(saves[saves.length - 1] ?? payload), ...(supported ? { magpie_defaults_supported: true } : {}),
    }), { headers: { "Content-Type": "application/json" } });
  }));
  render(<MemoryRouter><SettingsPage open onOpenChange={() => {}} /></MemoryRouter>);
  fireEvent.click(await screen.findByText(/高级设置 · 本机维护/));
  fireEvent.click(await screen.findByRole("button", { name: "模型接入" }));
  fireEvent.click(await screen.findByRole("button", { name: "编辑" }));
  return { saves, group: within(screen.getByRole("dialog")) };
}

it("opening settings does not migrate saved values; blanks save explicitly and keep exact model and zero temperature", async () => {
  const { saves, group } = await openProvider(true);
  const base = group.getByLabelText("API 地址");
  const temp = group.getByLabelText("温度（Temperature）");
  const limit = group.getByLabelText("最大输出长度");
  expect(base).toHaveValue("http://127.0.0.1:3425");
  expect(temp).toHaveValue(.7);
  expect(limit).toHaveValue(4096);
  expect(saves).toHaveLength(0);

  fireEvent.click(group.getByRole("button", { name: "使用 Magpie 默认" }));
  expect(base).toHaveValue("");
  expect(temp).toHaveValue(null);
  expect(limit).toHaveValue(null);
  expect(group.getByText(/一般请求兜底为 2000 token/)).toBeVisible();
  expect(saves).toHaveLength(0);
  fireEvent.change(temp, { target: { value: "0" } });
  fireEvent.click(group.getByRole("button", { name: /^保存$/ }));
  expect(await group.findByText(/模型服务已保存/)).toBeInTheDocument();
  expect(saves).toHaveLength(1);
  expect(saves[0]).toMatchObject({ providers: [{ api_base_url: "", temperature: 0, max_tokens: null, active_model: flash }] });
});

it("will not clear a Magpie URL against the old backend or fall through to a cloud address", async () => {
  const { saves, group } = await openProvider(false);
  expect(group.queryByRole("button", { name: "使用 Magpie 默认" })).not.toBeInTheDocument();
  fireEvent.change(group.getByLabelText("API 地址"), { target: { value: "" } });
  fireEvent.click(group.getByRole("button", { name: /^保存$/ }));
  expect(await group.findByText(/当前后端还不支持自动连接 Magpie/)).toBeVisible();
  expect(saves).toHaveLength(0);
});
