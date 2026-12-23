// 段 2-3：只点「保存草稿」→ 打开草稿箱抓取新草稿 ID → 落断点（不提交审核/不上架）。
// 用法（Ego Browser）：
//   ego-browser nodejs -e "globalThis.__DD_ARGS={space:'dd-wt26101392',styleKey:'wt26101392',jobPath:'E:/.../job.json'}; await import('file:///.../scripts/draft/ego_save.mjs')"
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { loadCheckpoint, saveCheckpoint, clickWhenEnabled } from "./ego_helpers.mjs";

const DRAFT_LIST_URL = "https://fxg.jinritemai.com/ffa/g/draft";

export async function run(args = {}) {
  const homeDir = args.homeDir || path.join(os.homedir(), ".doudian-listing-connector");
  let cp = args.styleKey ? loadCheckpoint(homeDir, args.styleKey) : null;
  const jobPath = args.jobPath || (cp && cp.job_path);
  const job = jobPath && fs.existsSync(jobPath) ? JSON.parse(fs.readFileSync(jobPath, "utf8")) : {};
  const styleKey = args.styleKey || job.style_key || (cp && cp.style_key);
  if (!styleKey) throw new Error("缺少 styleKey");
  cp = loadCheckpoint(homeDir, styleKey) || {};
  const space = args.space || cp.task_space || `dd-${styleKey}`;
  const task = await useTaskSpace(space);
  const page = task.page("p1");

  await clickWhenEnabled(page, "保存草稿", { timeout: 15000 });
  await page.waitForTimeout(4000);

  const listPage = await task.newPage();
  await listPage.goto(DRAFT_LIST_URL);
  await listPage.waitForTimeout(2500);
  let draftId = "";
  let candidates = [];
  for (let i = 0; i < 12; i++) {
    const found = await listPage.evaluate((title) => {
      const text = document.body.innerText || "";
      const ids = [...text.matchAll(/ID:(\d+)/g)].map((m) => m[1]);
      if (!ids.length) return { id: "", all: [] };
      if (ids.length === 1) return { id: ids[0], all: ids };
      // 多个草稿时按标题匹配所在行
      const idEls = [...document.querySelectorAll("*")].filter((e) => /^ID:\d+$/.test((e.innerText || "").trim()));
      for (const el of idEls) {
        let p = el;
        for (let d = 0; d < 8 && p; d++) {
          if (title && (p.innerText || "").includes(title)) {
            return { id: (el.innerText || "").trim().slice(3), all: ids };
          }
          p = p.parentElement;
        }
      }
      return { id: ids[0], all: ids };
    }, job.title || cp.title || "");
    candidates = found.all || [];
    if (found.id) {
      draftId = found.id;
      break;
    }
    await listPage.waitForTimeout(1500);
  }
  if (!draftId) {
    const body = await listPage.evaluate(() => (document.body.innerText || "").slice(-800));
    await listPage.close().catch(() => {});
    throw new Error("保存草稿后在草稿箱未找到草稿 ID；页面尾部: " + body.slice(0, 300));
  }
  await listPage.close().catch(() => {});
  const saved = saveCheckpoint(homeDir, styleKey, {
    style_key: styleKey,
    task_space: space,
    draft_id: draftId,
    step: "draft_saved",
    saved_at: new Date().toISOString(),
  });
  return { ok: true, step: "draft_saved", style_key: styleKey, draft_id: draftId, candidates, checkpoint: saved };
}

if (globalThis.__DD_ARGS) {
  const out = await run(globalThis.__DD_ARGS);
  console.log(JSON.stringify(out));
}