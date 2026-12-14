# `/tasks` TypeScript contract

FastAPI's tasks router is the source of truth. Only its paths and schemas are
exported, without starting the backend, reading a task, or calling a model.

With Node 22 and Python 3.10+, run from the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r scripts/task-api-codegen/requirements.txt
npm --prefix scripts/task-api-codegen ci --ignore-scripts
PYTHON="$PWD/.venv/bin/python" npm --prefix scripts/task-api-codegen run generate
PYTHON="$PWD/.venv/bin/python" npm --prefix scripts/task-api-codegen run check
```

If your active Python environment already has the versions above, you can
reuse it instead of creating a new one. Commit the regenerated
`web/src/lib/task-contract.gen.ts` with changes to the FastAPI contract; the
check exits nonzero if they drift.

The generator uses an isolated TypeScript 5 compiler for code generation;
the application still builds and checks the output with TypeScript 7. The
frontend uses only the generated types, with its existing fetch wrapper and
TanStack Query cache. No generated SDK or runtime dependency is bundled.
