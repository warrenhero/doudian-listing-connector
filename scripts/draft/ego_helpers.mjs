// 抖店上新段 2 的 Ego Browser 可复用控件帮手（基于 2026-12-23 真实建品页实测 DOM）。
// 使用方式：在 Ego nodejs 脚本中 import { ... } from "file:///.../scripts/draft/ego_helpers.mjs"
// 注意：Ego 每轮变量不跨脚本，需在每轮重新 useTaskSpace(...) 获取 page。
import fs from "node:fs";
import path from "node:path";

export function checkpointPath(homeDir, styleKey) {
  return path.join(homeDir, "browser-checkpoints", `${styleKey || "unknown"}.json`);
}

export function loadCheckpoint(homeDir, styleKey) {
  const fp = checkpointPath(homeDir, styleKey);
  if (!fs.existsSync(fp)) return null;
  return JSON.parse(fs.readFileSync(fp, "utf8"));
}

export function saveCheckpoint(homeDir, styleKey, patch) {
  const fp = checkpointPath(homeDir, styleKey);
  fs.mkdirSync(path.dirname(fp), { recursive: true });
  const cur = loadCheckpoint(homeDir, styleKey) || {};
  const next = { ...cur, ...patch, updated_at: new Date().toISOString() };
  fs.writeFileSync(fp, JSON.stringify(next, null, 2) + "\n", "utf8");
  return next;
}

export async function visibleOptions(page) {
  return await page.evaluate(() =>
    [...document.querySelectorAll(".ecom-g-select-item-option")]
      .filter((e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      })
      .map((e) => e.innerText.trim())
  );
}

export async function pickOption(page, text) {
  await page.waitForFunction(
    (t) =>
      [...document.querySelectorAll(".ecom-g-select-item-option")].some((e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && (e.innerText || "").trim() === t;
      }),
    text,
    { timeout: 5000 }
  ).catch(async () => {
    console.log("OPTIONS when missing [" + text + "]:", (await visibleOptions(page)).join(" | "));
  });
  const rect = await page.evaluate((t) => {
    const els = [...document.querySelectorAll(".ecom-g-select-item-option")].filter((e) => {
      const r = e.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && (e.innerText || "").trim() === t;
    });
    if (!els.length) return null;
    const e = els[0];
    e.scrollIntoView({ block: "center" });
    const r = e.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  }, text);
  if (!rect) throw new Error("option not found: " + text);
  await page.mouse.click(rect.x, rect.y, { label: "选择 " + text });
}

// 普通单选：字段容器统一用 [attr-field-id="属性名"]；选项为 .ecom-g-select-item-option
export async function selectSingle(page, fieldId, text) {
  await page.click(`[attr-field-id="${fieldId}"] .ecom-g-select-selector`);
  await page.waitForSelector(".ecom-g-select-item-option", { state: "visible", timeout: 5000 });
  await pickOption(page, text);
  await page.waitForFunction(
    ({ id, t }) => {
      const f = document.querySelector(`[attr-field-id="${id}"]`);
      return f && f.innerText.includes(t);
    },
    { id: fieldId, t: text },
    { timeout: 5000 }
  );
}

// 可搜索单选（如品牌）：先输入关键词，等后台结果，再选精确项
export async function searchAndPick(page, fieldId, query, text) {
  await page.click(`[attr-field-id="${fieldId}"] .ecom-g-select-selector`);
  await page.waitForSelector(".ecom-g-select-item-option", { state: "visible", timeout: 5000 }).catch(() => {});
  await page.fill(`[attr-field-id="${fieldId}"] .ecom-g-select-selection-search-input`, query);
  await page.waitForFunction(
    (t) =>
      [...document.querySelectorAll(".ecom-g-select-item-option")].some((e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && (e.innerText || "").trim() === t;
      }),
    text,
    { timeout: 10000 }
  );
  await pickOption(page, text);
}

// 允许自定义的单选（如适用年龄 18岁以上）：输入 -> 点“+新建字段” -> 填自定义属性 -> 确认 -> 重新打开选中
export async function createAndSelectCustom(page, fieldId, text) {
  await page.click(`[attr-field-id="${fieldId}"] .ecom-g-select-selector`);
  await page.waitForSelector(".ecom-g-select-item-option", { state: "visible", timeout: 5000 }).catch(() => {});
  await page.fill(`[attr-field-id="${fieldId}"] .ecom-g-select-selection-search-input`, text);
  await page.waitForFunction(
    (id) => {
      const d = [...document.querySelectorAll(".ecom-g-select-dropdown")].find(
        (e) => e.getBoundingClientRect().height > 0 && e.innerText.includes("新建")
      );
      return !!d;
    },
    fieldId,
    { timeout: 5000 }
  );
  const newBtn = await page.evaluate(() => {
    const d = [...document.querySelectorAll(".ecom-g-select-dropdown")].find(
      (e) => e.getBoundingClientRect().height > 0 && e.innerText.includes("新建")
    );
    const el = d && d.querySelector(".styles_newSKU__tOwhj");
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  });
  if (!newBtn) throw new Error("未找到 +新建 按钮: " + fieldId);
  await page.mouse.click(newBtn.x, newBtn.y, { label: "新建自定义值 " + text });
  await page.waitForSelector('input[placeholder="请输入自定义属性"]', { state: "visible", timeout: 5000 });
  await page.fill('input[placeholder="请输入自定义属性"]', text);
  await page.click('img[alt="确认"]');
  await page.waitForSelector('input[placeholder="请输入自定义属性"]', { state: "hidden", timeout: 5000 }).catch(() => {});
  // 新建后不会自动选中，重新打开并选择新选项
  await page.click(`[attr-field-id="${fieldId}"] .ecom-g-select-selector`);
  await page.waitForSelector(".ecom-g-select-item-option", { state: "visible", timeout: 5000 });
  await pickOption(page, text);
}

// 树形多选（里料材质/流行元素等）：输入关键词过滤虚拟列表，再点 .ecom-g-select-tree-title
export async function selectMultiBySearch(page, fieldId, values) {
  await page.click(`[attr-field-id="${fieldId}"] .ecom-g-select-selector`);
  await page.waitForTimeout(400);
  await page.evaluate((id) => document.querySelector(`[attr-field-id="${id}"] input`)?.focus(), fieldId);
  for (const value of values) {
    await page.keyboard.press("Control+A");
    await page.keyboard.press("Backspace");
    await page.keyboard.type(value);
    await page.waitForFunction(
      ({ v }) =>
        [...document.querySelectorAll(".ecom-g-select-tree-title")].some(
          (e) => e.getBoundingClientRect().height > 0 && e.innerText.trim() === v
        ),
      { v: value },
      { timeout: 5000 }
    );
    const rect = await page.evaluate((v) => {
      const els = [...document.querySelectorAll(".ecom-g-select-tree-title")].filter(
        (e) => e.getBoundingClientRect().height > 0 && e.innerText.trim() === v
      );
      if (!els.length) return null;
      els[0].scrollIntoView({ block: "center" });
      const r = els[0].getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
    }, value);
    if (!rect) throw new Error("多选项未找到: " + value);
    await page.mouse.click(rect.x, rect.y, { label: "勾选 " + value });
    await page.waitForTimeout(250);
  }
  await page.keyboard.press("Escape");
}

// 清空普通选择字段：优先点 clear 图标；失败时返回 false，需人工检查该字段是否已清空
export async function clearField(page, fieldId) {
  const rect = await page.evaluate((id) => {
    const f = document.querySelector(`[attr-field-id="${id}"]`);
    if (!f) return null;
    const el = f.querySelector('[class*="clear"]') || f.querySelector(".ecom-g-select-selection-item-remove");
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
  }, fieldId);
  if (!rect) return false;
  await page.mouse.click(rect.x, rect.y, { label: "清空 " + fieldId });
  await page.waitForTimeout(150);
  return true;
}