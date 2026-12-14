import { defineConfig } from "vite";
import tailwind from "@tailwindcss/vite";
export default defineConfig({
  plugins: [tailwind()],
  build: {
    rolldownOptions: { input: ["index.html", "terms.html", "privacy.html"] },
  },
});
