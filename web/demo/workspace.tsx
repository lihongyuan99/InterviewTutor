import { createContext, useContext, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Bookmark, ChevronRight, X } from "lucide-react";
import { Link } from "react-router";
import type { Demo, Session, tasks } from "./model";
import type { Bank } from "./questions";

export type Panel = "search" | "account" | "about" | "goal" | "alerts" | "reset" | null;
export type Task = ReturnType<typeof tasks>[number];
export type Launch = Pick<Session, "mode" | "ids" | "title" | "task">;
export const Workspace = createContext<{
  bank: Bank;
  data: Demo;
  update: (changes: Partial<Demo>) => void;
  open: (panel: Panel) => void;
  inspect: (id: string, task?: string) => void;
  start: (launch: Launch) => void;
  run: (task: Task) => void;
}>(null!);

export const useWorkspace = () => useContext(Workspace);

export function Modal({
  title,
  close,
  children,
  wide = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <Dialog.Root
      open
      onOpenChange={(show) => {
        if (!show) close();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="veil" />
        <Dialog.Content className={"modal" + (wide ? " wide" : "")} aria-describedby={undefined}>
          <div className="modal-header">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close className="icon-btn" aria-label="关闭">
              <X size={20} />
            </Dialog.Close>
          </div>
          <div className="modal-content">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function More({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="more">
      {children}
      <ChevronRight size={15} />
    </Link>
  );
}

export function Save({ id }: { id: string }) {
  const {
    data: { favorites },
    update,
  } = useWorkspace();
  const saved = favorites.includes(id);
  return (
    <button
      className={"icon-btn save" + (saved ? " saved" : "")}
      title={saved ? "取消收藏" : "收藏题目"}
      aria-pressed={saved}
      onClick={() => update({ favorites: saved ? favorites.filter((x) => x !== id) : [id, ...favorites] })}
    >
      <Bookmark size={18} fill={saved ? "currentColor" : "none"} />
    </button>
  );
}
