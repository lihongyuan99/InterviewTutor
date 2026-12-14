import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const schemaScript = fileURLToPath(new URL("schema.py", import.meta.url));
const output = fileURLToPath(new URL("../../web/src/lib/task-contract.gen.ts", import.meta.url));
const isolated = await mkdtemp(join(tmpdir(), "interview-tutor-task-api-"));
try {
  // No app lifespan, network/server, repository .env, or task-store access.
  const schema = JSON.parse(execFileSync(process.env.PYTHON || "python3", ["-I", "-B", schemaScript], {
    cwd: isolated,
    encoding: "utf8",
  }));
  const ast = await openapiTS(schema, {
    alphabetize: true,
    defaultNonNullable: false, // Pydantic request fields with defaults can be omitted.
  });
  const generated = "// Generated from the FastAPI tasks router. Do not edit.\n"
    + "// Run npm --prefix scripts/task-api-codegen run generate to refresh.\n\n"
    + astToString(ast);

  if (process.argv.includes("--check")) {
    const current = await readFile(output, "utf8").catch((error) => {
      if (error.code === "ENOENT") return "";
      throw error;
    });
    if (current !== generated) {
      console.error("Stale task-contract.gen.ts; run npm --prefix scripts/task-api-codegen run generate.");
      process.exitCode = 1;
    }
  } else {
    await writeFile(output, generated);
  }
} finally {
  await rm(isolated, { recursive: true, force: true });
}
