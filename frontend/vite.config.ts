// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development, /v1 goes to the API on port 8000; in production Caddy serves both.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/v1": "http://localhost:8000" } },
  build: { sourcemap: false },
  test: { environment: "jsdom", setupFiles: ["./src/test-setup.ts"] },
});
