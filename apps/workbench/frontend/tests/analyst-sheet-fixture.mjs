// A local harness for the editor contract. No production routing, backend calls, storage or model access.
import { createServer } from "vite";
import { realpathSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const fixtureSource = {
  title: "测试披露", url: "https://example.invalid/filing", period: "FY2025", unit: "百万元", ref: "测试版 1",
};
export const fixtureSeed = {
  title: "年度数据",
  rows: [["期间", "营业收入", "营业成本", "毛利率"], ["FY2023", 180, 108, "40%"], ["FY2024", 200, 110, "45%"], ["FY2025", 240, 120, "50%"]],
  sources: [fixtureSource], sourceCells: { B4: fixtureSource, C4: fixtureSource },
};

const root = fileURLToPath(new URL("../vite", import.meta.url));
export async function startSheetServer(port = 0) {
  const changed = structuredClone(fixtureSeed);
  changed.rows[3][1] = 260;
  changed.sourceCells.B4 = { ...fixtureSource, ref: "测试版 2" };
  const server = await createServer({
    root, configFile: false, appType: "custom", logLevel: "error",
    cacheDir: resolve(root, "../node_modules/.vite-analyst-sheet-tests"),
    server: {
      host: "127.0.0.1", port, strictPort: !!port, hmr: false,
      fs: { allow: [root, realpathSync(resolve(root, "../node_modules"))] },
    },
    optimizeDeps: { entries: ["src/app/desk/SheetEditor.tsx"], include: ["react", "react-dom/client", "lucide-react"] },
    plugins: [{
      name: "analyst-sheet-fixture",
      configureServer(vite) {
        vite.middlewares.use((req, res, next) => {
          if (req.url?.split("?")[0] !== "/") return next();
          res.setHeader("Content-Type", "text/html; charset=utf-8");
          res.end('<!doctype html><html lang="zh-CN"><head><title>表格编辑验证</title><link rel="icon" href="data:,">' +
            '<style>body{margin:0}.test-host{height:100dvh;display:flex;min-height:0;min-width:0;--desk-accent:#24599b}</style></head>' +
            '<body><div class="fin-frame test-host"></div><script type="module" src="/sheet-fixture.js"></script></body></html>');
        });
      },
      resolveId(id) { if (id === "/sheet-fixture.js") return resolve(root, "sheet-fixture.js"); },
      load(id) {
        if (!id.endsWith("sheet-fixture.js")) return;
        return `
          import React from "react";
          import { createRoot } from "react-dom/client";
          import "./src/app/workspace-type.css";
          import SheetEditor from "./src/app/desk/SheetEditor.tsx";
          import { ExtraMedia } from "./src/app/desk/MediaContext.ts";
          const query = new URLSearchParams(location.search);
          const seed = ${JSON.stringify(fixtureSeed)};
          const tables = [${JSON.stringify(changed)}];
          const trace = window.sheetTrace = { writes: 0, events: [], asks: [], figures: [], inserted: [], seed };
          const library = ["entry-a12345", "entry-b12345"].map(id => ({ id, kind: "sheet", title: "同名稿", revision: 3 }));
          function Host() {
            const [data, set] = React.useState(query.has("empty") ? {} : {seed});
            const [linked, pick] = React.useState([]);
            const media = query.has("project") ? {
              entries: library.filter(e => !linked.some(t => t.originId === e.id)),
              select: async entry => pick(items => [...items, {
                title: "同名稿 / 历史", sheetId: "s1", originId: entry.id, originRevision: entry.revision,
                rows: [["期间", "收入"], ["FY2025", entry.id.endsWith("a12345") ? 45 : 66]],
                sources: [{title: "同名稿 · v3", ref: entry.id + " · 123456abcdef"}],
              }]),
              inserted: table => trace.inserted.push(table.originId)
            } : undefined;
            trace.data = data;
            trace.restore = set;
            return React.createElement(ExtraMedia.Provider, { value: media }, React.createElement(SheetEditor, {
              id: "document", title: "测试表", project: "project", data, tables: media ? linked : tables, figures: [],
              readOnly: query.has("readOnly"), onNotify: msg => trace.events.push(msg),
              onFigure: figure => trace.figures.push(figure), onAsk: selection => trace.asks.push(selection),
              onSelection: selection => trace.selection = selection,
              onChange: value => { trace.writes++; set(value); }
            }));
          }
          createRoot(document.querySelector(".test-host")).render(React.createElement(React.StrictMode, null, React.createElement(Host)));
        `;
      },
    }],
  });
  await server.listen();
  return { server, url: "http://127.0.0.1:" + server.httpServer.address().port + "/" };
}
