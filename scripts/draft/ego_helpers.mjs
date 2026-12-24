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
  await page.waitForFunction(() => document.querySelectorAll(".ecom-g-select-tree-title").length > 0, undefined, { timeout: 3000 }).catch(() => {});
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
    // 条件等待：已选 tag 出现在字段内即视为勾选生效
    await page
      .waitForFunction(
        ({ id, v }) => {
          const f = document.querySelector(`[attr-field-id="${id}"]`);
          return !!f && (f.innerText || "").replace(/\s+/g, "").includes(v.replace(/\s+/g, ""));
        },
        { id: fieldId, v: value },
        { timeout: 2000 }
      )
      .catch(() => {});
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
  await page
    .waitForFunction(
      (id) => {
        const f = document.querySelector(`[attr-field-id="${id}"]`);
        return !f || !(f.querySelector('[class*="clear"]') || f.querySelector(".ecom-g-select-selection-item-remove"));
      },
      fieldId,
      { timeout: 1500 }
    )
    .catch(() => {});
  return true;
}

// ---------- 20261223 优化：固定流程可复用帮手 ----------
export function normText(s) {
  return String(s ?? "").replace(/\s+/g, "").replace(/[>＞]/g, "");
}

export async function clickAt(page, rect, label) {
  if (!rect) throw new Error("点击目标不存在: " + (label || ""));
  await page.mouse.click(rect.x, rect.y, { label });
}

export async function rectBySelector(page, selector) {
  return await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "center" });
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
  }, selector);
}

// 等按钮可用（非 disabled）后点击；text 为按钮可见文字（包含匹配）
export async function clickWhenEnabled(page, text, { timeout = 20000, within = null } = {}) {
  await page.waitForFunction(
    ({ text, within }) => {
      const root = within ? document.querySelector(within) : document;
      if (!root) return false;
      const els = [...root.querySelectorAll("button")];
      return els.some((b) => (b.innerText || "").includes(text) && !b.disabled);
    },
    { text, within },
    { timeout }
  );
  const rect = await page.evaluate(
    ({ text, within }) => {
      const root = within ? document.querySelector(within) : document;
      const b = [...root.querySelectorAll("button")].find((x) => (x.innerText || "").includes(text) && !x.disabled);
      if (!b) return null;
      b.scrollIntoView({ block: "center" });
      const r = b.getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
    },
    { text, within }
  );
  await clickAt(page, rect, text);
}

export async function waitUploadsIdle(page, timeout = 60000) {
  // 条件等待：先等「上传中」出现（短超时；未出现视为上传已即时完成），再等它消失；不再固定 sleep
  await page
    .waitForFunction(() => (document.body.innerText || "").includes("上传中"), undefined, { timeout: 500 })
    .catch(() => {});
  await page
    .waitForFunction(() => !(document.body.innerText || "").includes("上传中"), undefined, { timeout })
    .catch(() => {});
}

// 轮询读取直到连续 stable 次结果一致：用于列表/异步渲染没有明确 DOM 标志的场景，替代固定 sleep
export async function waitStable(readFn, { interval = 200, stable = 2, timeout = 8000 } = {}) {
  const t0 = Date.now();
  let last = null;
  let same = 0;
  while (Date.now() - t0 < timeout) {
    let cur = null;
    try {
      cur = JSON.stringify(await readFn());
    } catch (e) {
      cur = null;
    }
    if (cur !== null && cur === last) {
      same++;
      if (same >= stable) return JSON.parse(cur);
    } else {
      last = cur;
      same = 1;
    }
    await new Promise((r) => setTimeout(r, interval));
  }
  return last === null ? null : JSON.parse(last);
}

// 类目：若 AI 已推荐正确类目则跳过；否则打开「手动选择类目/修改」，在推荐项里选中目标路径并确认
export async function ensureCategory(page, targetPath) {
  const targetNorm = normText(targetPath);
  const readCat = async () =>
    await page.evaluate(() => {
      const el = document.querySelector('[attr-field-id="商品类目"]') || document.querySelector('[class*="categorySelectorV2"]');
      return el ? el.innerText.replace(/\s+/g, "") : "";
    });
  if ((await readCat()).includes(targetNorm)) return { skipped: true, category: targetPath };

  const openRect = await page.evaluate(() => {
    const cands = [...document.querySelectorAll("button,a,span,div")].filter(
      (e) => e.children.length === 0 && ["手动选择类目", "修改"].includes((e.innerText || "").trim())
    );
    let el = cands.find((e) => (e.innerText || "").trim() === "手动选择类目");
    if (!el) {
      const cat = document.querySelector('[attr-field-id="商品类目"]');
      el = cat ? [...cat.querySelectorAll("button,a,span,div")].find((e) => (e.innerText || "").trim() === "修改") : null;
    }
    if (!el) return null;
    el.scrollIntoView({ block: "center" });
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
  });
  if (!openRect) throw new Error("未找到「手动选择类目/修改」入口，当前类目文本: " + (await readCat()));
  await clickAt(page, openRect, "手动选择类目");
  await page.waitForFunction(
    () => [...document.querySelectorAll(".ecom-g-modal")].some((e) => e.getBoundingClientRect().height > 0 && e.innerText.includes("选择类目")),
    undefined,
    { timeout: 8000 }
  );

  // 候选：智能推荐/最近创建里的面包屑项（服装 > ... > 卫衣），逐个点选，直到“已选”归一化后包含目标路径
  const candidateCount = await page.evaluate(() => {
    const modal = [...document.querySelectorAll(".ecom-g-modal")].find((e) => e.getBoundingClientRect().height > 0);
    if (!modal) return 0;
    const items = [...modal.querySelectorAll(".style_item__vB81m")].filter((e) => {
      const r = e.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && (e.innerText || "").includes(">");
    });
    return items.length;
  });
  if (!candidateCount) throw new Error("类目弹窗未找到推荐项");
  let matched = false;
  let lastSel = "";
  for (let i = 0; i < candidateCount; i++) {
    const rect = await page.evaluate((idx) => {
      const modal = [...document.querySelectorAll(".ecom-g-modal")].find((e) => e.getBoundingClientRect().height > 0);
      const items = [...modal.querySelectorAll(".style_item__vB81m")].filter((e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && (e.innerText || "").includes(">");
      });
      const el = items[idx];
      if (!el) return null;
      el.scrollIntoView({ block: "center" });
      const r = el.getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2, text: el.innerText.trim() };
    }, i);
    if (!rect) continue;
    const readSel = async () =>
      await page.evaluate(() => {
        const modal = [...document.querySelectorAll(".ecom-g-modal")].find((e) => e.getBoundingClientRect().height > 0);
        if (!modal) return "";
        const el = modal.querySelector('[class*="selectedCategory"]');
        return el ? el.innerText.replace(/\s+/g, "") : "";
      });
    const prevSel = await readSel();
    await page.mouse.click(rect.x, rect.y, { label: "类目推荐 " + rect.text });
    // 条件等待：已选类目文本发生变化（或命中目标）即认为点击已生效
    await page
      .waitForFunction(
        (prev) => {
          const modal = [...document.querySelectorAll(".ecom-g-modal")].find((e) => e.getBoundingClientRect().height > 0);
          if (!modal) return false;
          const el = modal.querySelector('[class*="selectedCategory"]');
          const sel = el ? el.innerText.replace(/\s+/g, "") : "";
          return sel !== prev;
        },
        prevSel,
        { timeout: 2000 }
      )
      .catch(() => {});
    const sel = await readSel();
    lastSel = sel;
    if (normText(sel).includes(targetNorm)) {
      matched = true;
      break;
    }
  }
  if (!matched) throw new Error(`类目推荐未命中 ${targetPath}；最后已选=${lastSel}`);
  // 弹窗「确认」按钮用 DOM click（滚动后鼠标坐标点击偶发失效，会导致 8s 等待超时）
  const clickConfirm = async () =>
    await page.evaluate(() => {
      const modal = [...document.querySelectorAll(".ecom-g-modal")].find((e) => e.getBoundingClientRect().height > 0);
      if (!modal) return false;
      const b = [...modal.querySelectorAll("button")].find(
        (x) => ["确认", "确定"].includes((x.innerText || "").trim()) && !x.disabled
      );
      if (!b) return false;
      b.scrollIntoView({ block: "center" });
      for (const type of ["mousedown", "mouseup"]) {
        b.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true }));
      }
      b.click();
      return true;
    });
  if (!(await clickConfirm())) throw new Error("类目弹窗未找到确认按钮");
  // 条件等待：确认按钮被禁用或弹窗开始关闭即认为点击已生效（不再固定等 400ms）
  await page
    .waitForFunction(() => {
      const modal = [...document.querySelectorAll(".ecom-g-modal")].find(
        (e) => e.getBoundingClientRect().height > 0 && (e.innerText || "").includes("选择类目")
      );
      if (!modal) return true;
      const b = [...modal.querySelectorAll("button")].find((x) => ["确认", "确定"].includes((x.innerText || "").trim()));
      return !b || b.disabled;
    }, undefined, { timeout: 1500 })
    .catch(() => {});
  const stillOpen = await page.evaluate(() =>
    [...document.querySelectorAll(".ecom-g-modal")].some(
      (e) => e.getBoundingClientRect().height > 0 && (e.innerText || "").includes("选择类目")
    )
  );
  if (stillOpen) await clickConfirm();
  await page.waitForFunction(
    ({ n }) => {
      const modal = [...document.querySelectorAll(".ecom-g-modal")].some((e) => e.getBoundingClientRect().height > 0 && e.innerText.includes("选择类目"));
      const cat = document.querySelector('[attr-field-id="商品类目"]') || document.querySelector('[class*="categorySelectorV2"]');
      return !modal && cat && cat.innerText.replace(/\s+/g, "").includes(n);
    },
    { n: targetNorm },
    { timeout: 8000 }
  );
  return { skipped: false, category: targetPath };
}

// 受控输入：先滚动到可见，再用真实鼠标点击 + 键盘输入/清空（比 page.fill 更贴近用户，能触发 React onChange）
export async function typeIntoRect(page, rect, text) {
  if (!rect) throw new Error("输入框不存在");
  await page.mouse.click(rect.x, rect.y);
  await page
    .waitForFunction(() => ["INPUT", "TEXTAREA"].includes((document.activeElement || {}).tagName), undefined, { timeout: 1000 })
    .catch(() => {});
  await page.keyboard.press("Control+A");
  const want = text === "" || text === null || text === undefined ? "" : String(text);
  if (want === "") {
    await page.keyboard.press("Backspace");
  } else {
    await page.keyboard.type(want, { delay: 40 });
  }
  // 条件等待：当前焦点输入框的值等于目标值
  await page
    .waitForFunction(
      (w) => {
        const a = document.activeElement;
        return !a || String(a.value ?? "") === w;
      },
      want,
      { timeout: 1500 }
    )
    .catch(() => {});
}