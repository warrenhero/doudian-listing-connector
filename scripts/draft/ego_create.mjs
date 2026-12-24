// 段 2-1：打开建品页 → 上传主图/详情/更多资料 → 填标题 → 选类目 → 确认生成 → 等 AI 预填完成。
// 用法（Ego Browser）：
//   ego-browser nodejs -e "globalThis.__DD_ARGS={jobPath:'E:/.../job.json',space:'dd-wt26101392'}; await import('file:///.../scripts/draft/ego_create.mjs')"
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  loadCheckpoint,
  saveCheckpoint,
  ensureCategory,
  clickWhenEnabled,
  waitUploadsIdle,
  normText,
} from "./ego_helpers.mjs";

const CREATE_URL = "https://fxg.jinritemai.com/ffa/g/create";

export async function run(args = {}) {
  const homeDir = args.homeDir || path.join(os.homedir(), ".doudian-listing-connector");
  const styleKeyGuess = args.styleKey || (args.jobPath ? path.basename(path.dirname(args.jobPath)) : "unknown");
  let cp = args.styleKey ? loadCheckpoint(homeDir, args.styleKey) : null;
  const jobPath = args.jobPath || (cp && cp.job_path);
  if (!jobPath) throw new Error("缺少 jobPath（工单 job.json 路径）");
  const job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
  const styleKey = args.styleKey || job.style_key || (cp && cp.style_key) || styleKeyGuess;
  cp = loadCheckpoint(homeDir, styleKey) || {};
  const space = args.space || cp.task_space || `dd-${styleKey}`;

  let task;
  try {
    task = await useTaskSpace(space);
  } catch (e) {
    task = await createTaskSpace(space);
  }
  const page = task.page("p1");
  await page.goto(CREATE_URL);
  await page.waitForSelector("#pg-title-input", { timeout: 30000 });
  const url = await page.evaluate(() => location.href);
  if (/product_id=/.test(url)) throw new Error("当前页面已带 product_id，疑似已有草稿，不能按全新创建处理: " + url);

  saveCheckpoint(homeDir, styleKey, {
    style_key: styleKey,
    job_path: jobPath,
    task_space: space,
    step: "create_opened",
    images: job.images || {},
  });

  const images = job.images || {};
  const uploadOne = async (selector, files, label) => {
    if (!Array.isArray(files) || !files.length) return 0;
    // 抖店上传区的 input[type=file] 是 display:none，默认 visible 等待会 15s 超时；必须用 attached
    await page.waitForSelector(selector, { timeout: 15000, state: "attached" });
    await page.setInputFiles(selector, files);
    await waitUploadsIdle(page);
    return files.length;
  };

  const nMain = await uploadOne('input[type=file][accept="image/*"]', images.main, "main");
  const nDetail = await uploadOne('input[type=file][accept=".png,.jpg,.jpeg"]', images.detail, "detail");
  const nMore = await uploadOne('input[type=file][accept*=".xlsx"]', images.more, "more");
  console.log(JSON.stringify({ uploaded: { main: nMain, detail: nDetail, more: nMore } }));

  await page.fill("#pg-title-input", job.title || "");
  const titleNow = await page.evaluate(() => document.querySelector("#pg-title-input")?.value || "");
  if (titleNow !== (job.title || "")) throw new Error("标题写入校验失败");

  const catRes = await ensureCategory(page, job.category_path || "");
  console.log(JSON.stringify({ category: catRes }));

  await clickWhenEnabled(page, "确认信息，继续生成", { timeout: 20000 });
  // 条件等待：生成中提示消失（不再先固定等 2s）
  await page.waitForFunction(
    () => {
      const t = document.body.innerText || "";
      return !t.includes("确认信息，继续生成") && !t.includes("预计需要");
    },
    undefined,
    { timeout: 120000 }
  );
  // 条件等待：属性区（品牌）出现即认为 AI 预填完成（替代固定等 1.2s；超时由下方 state 校验给出明确报错）
  await page.waitForSelector('[attr-field-id="品牌"]', { timeout: 120000, state: "attached" }).catch(() => {});

  const state = await page.evaluate(() => {
    const catEl = document.querySelector('[attr-field-id="商品类目"]') || document.querySelector('[class*="categorySelectorV2"]');
    const titleEl = document.querySelector("#pg-title-input") || document.querySelector('[attr-field-id="商品标题"] input');
    return {
      url: location.href,
      category: catEl ? catEl.innerText.replace(/\s+/g, " ") : "",
      title: titleEl ? titleEl.value : "",
      hasAttrs: !!document.querySelector('[attr-field-id="品牌"]'),
      bodyHasAssistant: document.body.innerText.includes("智能填写助手"),
    };
  });
  if (!normText(state.category).includes(normText(job.category_path || ""))) {
    throw new Error("生成后类目校验失败: " + state.category);
  }
  if (!state.hasAttrs) throw new Error("生成后未出现属性区，可能 AI 预填未完成");

  const saved = saveCheckpoint(homeDir, styleKey, {
    step: "generated",
    generated: true,
    title: job.title,
    category: job.category_path,
    task_space: space,
  });
  await page.screenshot({ path: path.join(homeDir, "browser-checkpoints", `${styleKey}-generated.png`), fullPage: true }).catch(() => {});
  return { ok: true, step: "generated", style_key: styleKey, task_space: space, state, checkpoint: saved };
}

if (globalThis.__DD_ARGS) {
  const out = await run(globalThis.__DD_ARGS);
  console.log(JSON.stringify(out));
}