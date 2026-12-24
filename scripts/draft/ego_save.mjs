// 段 2-3：只点「保存草稿」→ 打开草稿箱抓取新草稿 ID → 落断点（不提交审核/不上架）。
// 用法（Ego Browser）：
//   ego-browser nodejs -e "globalThis.__DD_ARGS={space:'dd-wt26101392',styleKey:'wt26101392',jobPath:'E:/.../job.json'}; await import('file:///.../scripts/draft/ego_save.mjs')"
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { loadCheckpoint, saveCheckpoint, clickWhenEnabled, waitStable } from "./ego_helpers.mjs";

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

  // 先打开草稿箱记录保存前已有草稿 ID：草稿箱已有同名草稿时，保存后以「新增的 ID」为准
  const listPage = await task.newPage();
  await listPage.goto(DRAFT_LIST_URL);
  const readIds = async () =>
    await listPage.evaluate(() => [...((document.body.innerText || "").matchAll(/ID:(\d+)/g))].map((m) => m[1]));
  // 条件等待：草稿箱列表内容连续两次一致（替代固定等 2s）
  const beforeIds = (await waitStable(readIds, { timeout: 10000 })) || [];

  await clickWhenEnabled(page, "保存草稿", { timeout: 15000 });
  // 条件等待：出现保存成功提示（替代固定等 4s）；未命中则由下方草稿箱轮询兜底
  await page
    .waitForFunction(() => /保存成功|保存草稿成功|已保存至草稿箱/.test(document.body.innerText || ""), undefined, { timeout: 10000 })
    .catch(() => {});
  await listPage.reload().catch(() => {});
  // 条件等待：刷新后的列表内容稳定（替代固定等 2.5s）
  await waitStable(readIds, { timeout: 10000 }).catch(() => {});

  const matchByTitle = async (title) =>
    await listPage.evaluate((t) => {
      const ids = [...((document.body.innerText || "").matchAll(/ID:(\d+)/g))].map((m) => m[1]);
      if (!ids.length) return "";
      if (ids.length === 1) return ids[0];
      // 多个草稿时按标题匹配所在行
      const idEls = [...document.querySelectorAll("*")].filter((e) => /^ID:\d+$/.test((e.innerText || "").trim()));
      for (const el of idEls) {
        let p = el;
        for (let d = 0; d < 8 && p; d++) {
          if (t && (p.innerText || "").includes(t)) return (el.innerText || "").trim().slice(3);
          p = p.parentElement;
        }
      }
      return ids[0];
    }, title);

  let draftId = "";
  let candidates = [];
  for (let i = 0; i < 12; i++) {
    const ids = await readIds();
    candidates = ids;
    const fresh = ids.filter((id) => !beforeIds.includes(id));
    if (fresh.length === 1) {
      draftId = fresh[0];
      break;
    }
    if (ids.length && beforeIds.length === 0) {
      // 保存前草稿箱未读到条目（可能为空/未加载）：退回按标题匹配
      const byTitle = await matchByTitle(job.title || cp.title || "");
      if (byTitle) {
        draftId = byTitle;
        break;
      }
    } else if (fresh.length > 1) {
      const byTitle = await matchByTitle(job.title || cp.title || "");
      if (byTitle && fresh.includes(byTitle)) {
        draftId = byTitle;
        break;
      }
    }
    await listPage
      .waitForFunction(
        (prev) => {
          const ids = [...((document.body.innerText || "").matchAll(/ID:(\d+)/g))].map((m) => m[1]);
          return JSON.stringify(ids) !== JSON.stringify(prev);
        },
        candidates,
        { timeout: 1500 }
      )
      .catch(() => {});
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