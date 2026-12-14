import { Navigate, useLocation, useParams } from "react-router";

// Preserve old links and Back navigation while sharing the live tutor composer.
export function LearnPage() {
  const { goalId = "" } = useParams();
  const { search, hash, state } = useLocation();
  const params = new URLSearchParams(search);
  params.set("knowledge", "1");
  if (!params.has("q") && typeof state?.prompt === "string") params.set("q", state.prompt);
  return <Navigate to={{ pathname: `/goals/${encodeURIComponent(goalId)}/tutor`, search: params.toString(), hash }}
    state={state} replace />;
}
