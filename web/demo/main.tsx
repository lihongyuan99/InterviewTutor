import { createRoot } from "react-dom/client";
import { HashRouter } from "react-router";
import bankURL from "../../data/knowledge_parsed.json?url";
import { indexQuestions } from "./questions";
import { App } from "./App";
import "./style.css";
import "../src/shared/workbench.css";
import "./pages.css";

const root = createRoot(document.getElementById("root")!);
async function boot() {
  try {
    const response = await fetch(bankURL);
    const bank = indexQuestions((await response.json()).questions);
    root.render(
      <HashRouter>
        <App bank={bank} />
      </HashRouter>,
    );
  } catch {
    root.render(
      <div className="loading">
        题库加载失败，请检查网络连接。
        <button className="primary" onClick={() => location.reload()}>
          重新加载
        </button>
      </div>,
    );
  }
}
boot();
