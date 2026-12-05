import { defineConfig } from "@hey-api/openapi-ts";

// Run by `mise run types`, which writes the input.
export default defineConfig({
  input: "src/api/openapi.json",
  output: "src/api/gen",
  plugins: ["@hey-api/typescript", "@hey-api/sdk", "@hey-api/client-fetch", "@tanstack/react-query"],
});
