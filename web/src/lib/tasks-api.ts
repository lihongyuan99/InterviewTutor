import { apiGet, apiSend } from "./api";
import type { paths } from "./task-contract.gen";

type ListTasks = paths["/tasks"]["get"];
type GetTask = paths["/tasks/{task_id}"]["get"];
type UpsertTask = paths["/tasks"]["post"];
type UpdateTask = paths["/tasks/{task_id}"]["patch"];
type UpdateTaskStatus = paths["/tasks/{task_id}/status"]["patch"];
type DeleteTask = paths["/tasks/{task_id}"]["delete"];

export type GoalTask = GetTask["responses"][200]["content"]["application/json"];

const taskCollection = "/tasks" satisfies keyof paths;
const taskPath = (id: string) => `${taskCollection}/${encodeURIComponent(id)}`;

export async function listTasks(): Promise<GoalTask[]> {
  return (await apiGet<ListTasks["responses"][200]["content"]["application/json"]>(taskCollection)).tasks;
}

export function getTask(id: string): Promise<GoalTask> {
  return apiGet(taskPath(id));
}

export function upsertTask(body: UpsertTask["requestBody"]["content"]["application/json"]): Promise<GoalTask> {
  return apiSend(taskCollection, "POST", body);
}

export function updateTask(
  id: string,
  body: UpdateTask["requestBody"]["content"]["application/json"],
): Promise<GoalTask> {
  return apiSend(taskPath(id), "PATCH", body);
}

export function updateTaskStatus(
  id: string,
  body: UpdateTaskStatus["requestBody"]["content"]["application/json"],
): Promise<GoalTask> {
  return apiSend(`${taskPath(id)}/status`, "PATCH", body);
}

export function deleteTask(id: string): Promise<DeleteTask["responses"][200]["content"]["application/json"]> {
  return apiSend(taskPath(id), "DELETE");
}
