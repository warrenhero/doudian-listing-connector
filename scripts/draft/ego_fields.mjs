// 段 2-2：清场字段 → 颜色/尺码规格 → 3:4 主图 → 尺码表身高/体重区间（清掉 AI 估算三围）。
// 用法（Ego Browser，先生成并完成 ego_create.mjs）：
//   ego-browser nodejs -e "globalThis.__DD_ARGS={jobPath:'E:/.../job.json',space:'dd-wt26101392'}; await import('file:///.../scripts/draft/ego_fields.mjs')"
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  loadCheckpoint,
  saveCheckpoint,
  waitUploadsIdle,
  typeIntoRect,
} from "./ego_helpers.mjs";

async function specValues(page, specName) {
  return await page.evaluate((spec) => {
    const box = document.getElementById("skuValue-" + spec);
    if (!box) return [];
    return [...box.querySelectorAll(".style_skuValueInput__fpVup")]
      .filter((e) => !String(e.className || "").includes("style_forCreate"))
      .map((e) => {
        const l = e.querySelector(".ecom-g-cascader-picker-label");
        return (l ? l.innerText : e.innerText || "").trim();
      })
      .filter(Boolean);
  }, specName);
}

async function removeSpecValues(page, specName) {
  const sel = `#skuValue-${specName} .style_skuValueInput__fpVup [data-kora="删除规格值"]`;
  let removed = 0;
  for (let i = 0; i < 15; i++) {
    const n = await page.evaluate((s) => document.querySelectorAll(s).length, sel);
    if (!n) break;
    await page.click(sel);
    removed++;
    // 条件等待：该规格值节点数减少即认为删除已生效
    await page
      .waitForFunction(
        ({ s, before }) => document.querySelectorAll(s).length < before,
        { s: sel, before: n },
        { timeout: 2000 }
      )
      .catch(() => {});
  }
  return removed;
}

async function selectCascaderValue(page, specName, value) {
  const inputSel = `#skuValue-${specName} .style_forCreate__c19CW .ecom-g-cascader-input-multiple`;
  await page.click(inputSel);
  // 条件等待：输入框获得焦点后再键入
  await page
    .waitForFunction(
      (sel) => {
        const el = document.querySelector(sel);
        return !!el && (el === document.activeElement || el.contains(document.activeElement));
      },
      inputSel,
      { timeout: 1500 }
    )
    .catch(() => {});
  await page.keyboard.type(String(value), { delay: 50 });
  const appeared = await page
    .waitForFunction(
      (v) => {
        const pop = [...document.querySelectorAll(".ecom-g-cascader-menus")].find((e) => e.getBoundingClientRect().height > 0);
        return !!pop && (pop.innerText || "").includes(v);
      },
      String(value),
      { timeout: 5000 }
    )
    .then(() => true)
    .catch(() => false);
  if (!appeared) {
    await page.keyboard.press("Enter");
    // 条件等待：该规格值出现在已选集合里
    await page
      .waitForFunction(
        ({ spec, v }) => {
          const box = document.getElementById("skuValue-" + spec);
          return !!box && (box.innerText || "").replace(/\s+/g, "").includes(v);
        },
        { spec: specName, v: String(value).replace(/\s+/g, "") },
        { timeout: 2000 }
      )
      .catch(() => {});
  } else {
    const picked = await page.evaluate((v) => {
      const pop = [...document.querySelectorAll(".ecom-g-cascader-menus")].find((e) => e.getBoundingClientRect().height > 0);
      if (!pop) return null;
      const items = [...pop.querySelectorAll(".ecom-g-cascader-menu-item")].filter((e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      });
      const norm = (s) => String(s || "").replace(/\s+/g, "");
      const list = items.map((e, i) => ({ i, text: norm(e.innerText) }));
      const pick =
        list.find((x) => x.text === v) ||
        list.find((x) => x.text.endsWith("/" + v)) ||
        list.find((x) => x.text.endsWith(v)) ||
        list.find((x) => x.text.includes(v));
      if (!pick) return { error: list.map((x) => x.text).join(" | ") };
      const el = items[pick.i];
      el.scrollIntoView({ block: "center" });
      const r = el.getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2, text: pick.text };
    }, String(value));
    if (!picked || picked.error) throw new Error(`规格候选未找到 ${value}（${specName}）: ${picked ? picked.error : "popup missing"}`);
    await page.mouse.click(picked.x, picked.y, { label: `选择规格值 ${value}` });
    // 条件等待：确定按钮出现（或弹层已关）
    await page
      .waitForFunction(
        () => {
          const pop = [...document.querySelectorAll(".ecom-g-cascader-menus")].find((e) => e.getBoundingClientRect().height > 0);
          if (!pop) return true;
          return !![...pop.querySelectorAll("button")].find((x) => (x.innerText || "").includes("确定"));
        },
        undefined,
        { timeout: 2000 }
      )
      .catch(() => {});
    const okRect = await page.evaluate(() => {
      const pop = [...document.querySelectorAll(".ecom-g-cascader-menus")].find((e) => e.getBoundingClientRect().height > 0);
      if (!pop) return null;
      const b = [...pop.querySelectorAll("button")].find((x) => (x.innerText || "").includes("确定"));
      if (!b) return null;
      const r = b.getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
    });
    if (okRect) {
      await page.mouse.click(okRect.x, okRect.y, { label: "确定规格" });
      // 条件等待：已选值文本包含目标值
      await page
        .waitForFunction(
          ({ spec, v }) => {
            const box = document.getElementById("skuValue-" + spec);
            return !!box && (box.innerText || "").replace(/\s+/g, "").includes(v);
          },
          { spec: specName, v: String(value).replace(/\s+/g, "") },
          { timeout: 2500 }
        )
        .catch(() => {});
    }
  }
  return await specValues(page, specName);
}

async function clearFields(page, fields) {
  // 用 DOM click 清空：兼容多选 tag 的 remove 图标与可清除单选的 clear 图标。
  // 不能 page.click(selector)：多选值会有多个 remove 节点触发严格模式歧义，且字段常在折叠区外。
  const out = [];
  for (const id of fields) {
    let removed = 0;
    for (let i = 0; i < 12; i++) {
      const res = await page.evaluate((fid) => {
        const f = document.querySelector(`[attr-field-id="${fid}"]`);
        if (!f) return { kind: "no_field", before: 0 };
        const all = f.querySelectorAll(".ecom-g-select-selection-item-remove, .ecom-g-select-clear");
        const el = all[0];
        if (!el) return { kind: "none", before: 0 };
        const before = all.length;
        for (const type of ["mousedown", "mouseup"]) {
          el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true }));
        }
        el.click();
        return { kind: "cleared", before };
      }, id);
      if (res.kind !== "cleared") break;
      removed++;
      // 条件等待：可清除节点数减少（替代固定等 350ms）
      await page
        .waitForFunction(
          ({ fid, before }) => {
            const f = document.querySelector(`[attr-field-id="${fid}"]`);
            if (!f) return true;
            return f.querySelectorAll(".ecom-g-select-selection-item-remove, .ecom-g-select-clear").length < before;
          },
          { fid: id, before: res.before },
          { timeout: 1500 }
        )
        .catch(() => {});
    }
    const text = await page.evaluate((fid) => {
      const f = document.querySelector(`[attr-field-id="${fid}"]`);
      return f ? f.innerText.trim().replace(/\s+/g, " ").slice(0, 120) : null;
    }, id);
    out.push({ field: id, removed, text });
  }
  return out;
}

async function uploadMain34(page, files) {
  if (!Array.isArray(files) || !files.length) return { skipped: true, reason: "no_files" };
  const state = await page.evaluate(() => {
    const f = document.querySelector('[attr-field-id="主图3:4"]');
    if (!f) return { exists: false };
    return { exists: true, need: f.innerText.includes("上传主图") };
  });
  if (!state.exists) return { skipped: true, reason: "no_section" };
  if (!state.need) return { skipped: true, reason: "already_uploaded" };
  await page.evaluate(() => {
    const f = document.querySelector('[attr-field-id="主图3:4"]');
    const el = f && f.querySelector("input[type=file]");
    if (el) el.setAttribute("data-dd-main34", "1");
  });
  await page.setInputFiles('[data-dd-main34="1"]', files[0]);
  await waitUploadsIdle(page);
  const after = await page.evaluate(() => document.querySelector('[attr-field-id="主图3:4"]')?.innerText.trim().replace(/\s+/g, " ").slice(0, 140));
  return { uploaded: true, after };
}

async function sizeTableSummary(page) {
  return await page.evaluate(() => {
    const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
    if (!table) return null;
    return [...table.querySelectorAll("tbody tr")]
      .filter((tr) => tr.querySelector("td input"))
      .map((tr) => ({
        size: (tr.querySelector("td input")?.value || "").trim(),
        cells: [...tr.children].map((td) => [...td.querySelectorAll("input")].map((i) => i.value)),
      }));
  });
}

async function readSizeCell(page, size, tdIndex, inputIndex) {
  return await page.evaluate(
    ({ size, tdIndex, inputIndex }) => {
      const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
      if (!table) return null;
      const tr = [...table.querySelectorAll("tbody tr")].find((row) => {
        const inp = row.children[0]?.querySelector("input");
        return inp && inp.value.trim() === size;
      });
      if (!tr) return null;
      const inputs = [...(tr.children[tdIndex]?.querySelectorAll("input") || [])];
      const el = inputs[inputIndex];
      return el ? el.value : null;
    },
    { size, tdIndex, inputIndex }
  );
}

async function sizeCellRect(page, size, tdIndex, inputIndex) {
  return await page.evaluate(
    ({ size, tdIndex, inputIndex }) => {
      const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
      if (!table) return null;
      const tr = [...table.querySelectorAll("tbody tr")].find((row) => {
        const inp = row.children[0]?.querySelector("input");
        return inp && inp.value.trim() === size;
      });
      if (!tr) return null;
      const inputs = [...(tr.children[tdIndex]?.querySelectorAll("input") || [])];
      const el = inputs[inputIndex];
      if (!el) return null;
      el.scrollIntoView({ block: "center", inline: "center" });
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
    },
    { size, tdIndex, inputIndex }
  );
}

async function ensureSizeRows(page, expectedSizes) {
  const hasAll = async () => {
    const rows = await sizeTableSummary(page);
    return !!rows && expectedSizes.every((s) => rows.some((r) => r.size === s));
  };
  await page
    .waitForFunction(
      (sizes) => {
        const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
        if (!table) return false;
        const vals = [...table.querySelectorAll("tbody tr td:first-child input")].map((i) => String(i.value || "").trim());
        return sizes.every((s) => vals.includes(s));
      },
      expectedSizes,
      { timeout: 5000 }
    )
    .catch(() => {});
  if (await hasAll()) return await sizeTableSummary(page);
  const addRect = await page.evaluate(() => {
    const b = [...document.querySelectorAll("button,a,span,div")].find(
      (e) => e.children.length === 0 && (e.innerText || "").trim() === "添加行"
    );
    if (!b) return null;
    b.scrollIntoView({ block: "center" });
    const r = b.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  });
  if (addRect) {
    const beforeRows = await page.evaluate(() => {
      const t = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
      return t ? t.querySelectorAll("tbody tr").length : 0;
    });
    await page.mouse.click(addRect.x, addRect.y, { label: "添加行" });
    // 条件等待：行数增加或目标尺码齐全（替代固定等 1s）
    await page
      .waitForFunction(
        ({ sizes, before }) => {
          const t = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
          if (!t) return false;
          const trs = [...t.querySelectorAll("tbody tr")];
          if (trs.length > before) return true;
          const vals = [...t.querySelectorAll("tbody tr td:first-child input")].map((i) => String(i.value || "").trim());
          return sizes.every((s) => vals.includes(s));
        },
        { sizes: expectedSizes, before: beforeRows },
        { timeout: 3000 }
      )
      .catch(() => {});
  }
  if (!(await hasAll())) {
    const rows = await sizeTableSummary(page);
    throw new Error("尺码表行未包含全部尺码: " + JSON.stringify(rows));
  }
  return await sizeTableSummary(page);
}

async function removeEmptySizeRows(page) {
  let removed = 0;
  const emptyCount = async () =>
    await page.evaluate(() => {
      const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
      if (!table) return 0;
      return [...table.querySelectorAll("tbody tr")].filter((tr) => {
        const inp = tr.querySelector("td input");
        return inp && !String(inp.value || "").trim();
      }).length;
    });
  for (let i = 0; i < 8; i++) {
    const before = await emptyCount();
    if (!before) break;
    const clicked = await page.evaluate(() => {
      const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
      if (!table) return false;
      const trs = [...table.querySelectorAll("tbody tr")];
      for (let j = trs.length - 1; j >= 0; j--) {
        const inp = trs[j].querySelector("td input");
        if (inp && !String(inp.value || "").trim()) {
          const d = [...trs[j].querySelectorAll("span")].find((e) => e.children.length === 0 && (e.innerText || "").trim() === "删除");
          if (d) {
            d.click();
            return true;
          }
        }
      }
      return false;
    });
    if (!clicked) break;
    removed++;
    // 条件等待：空行数减少（替代固定等 500ms）
    await page
      .waitForFunction(
        (n) => {
          const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
          if (!table) return true;
          const cnt = [...table.querySelectorAll("tbody tr")].filter((tr) => {
            const inp = tr.querySelector("td input");
            return inp && !String(inp.value || "").trim();
          }).length;
          return cnt < n;
        },
        before,
        { timeout: 1500 }
      )
      .catch(() => {});
  }
  return removed;
}

export async function run(args = {}) {
  const homeDir = args.homeDir || path.join(os.homedir(), ".doudian-listing-connector");
  let cp = args.styleKey ? loadCheckpoint(homeDir, args.styleKey) : null;
  const jobPath = args.jobPath || (cp && cp.job_path);
  if (!jobPath) throw new Error("缺少 jobPath");
  const job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
  const styleKey = args.styleKey || job.style_key || (cp && cp.style_key) || "unknown";
  cp = loadCheckpoint(homeDir, styleKey) || {};
  const space = args.space || cp.task_space || `dd-${styleKey}`;
  const task = await useTaskSpace(space);
  const page = task.page("p1");
  await page.waitForSelector('[attr-field-id="品牌"]', { timeout: 15000 });

  // 1) 清空 8 个清场字段
  const cleared = await clearFields(page, job.clear || []);
  console.log(JSON.stringify({ cleared }));

  // 2) 颜色分类 / 尺码大小
  let colorVals = await specValues(page, "颜色分类");
  if (!(colorVals.length === 1 && colorVals[0] === job.color)) {
    const removed = await removeSpecValues(page, "颜色分类");
    colorVals = await selectCascaderValue(page, "颜色分类", job.color);
    if (!(colorVals.length === 1 && colorVals[0] === job.color)) {
      throw new Error(`颜色分类调整失败: removed=${removed} now=${JSON.stringify(colorVals)} want=${job.color}`);
    }
  }
  let sizeVals = await specValues(page, "尺码大小");
  if (JSON.stringify(sizeVals) !== JSON.stringify(job.sizes || [])) {
    await removeSpecValues(page, "尺码大小");
    for (const s of job.sizes || []) await selectCascaderValue(page, "尺码大小", s);
    sizeVals = await specValues(page, "尺码大小");
    if (JSON.stringify(sizeVals) !== JSON.stringify(job.sizes || [])) {
      throw new Error(`尺码顺序调整失败: now=${JSON.stringify(sizeVals)} want=${JSON.stringify(job.sizes)}`);
    }
  }
  console.log(JSON.stringify({ colorVals, sizeVals }));

  // 3) 3:4 主图
  const main34 = await uploadMain34(page, (job.images || {}).main_3_4 || []);

  // 4) 尺码表：身高/体重区间 + 清空 AI 估算的衣长/胸围/肩宽/袖长
  const expectedSizes = job.sizes || [];
  let rows = await ensureSizeRows(page, expectedSizes);
  const removedEmpty = await removeEmptySizeRows(page);
  if (removedEmpty) rows = await sizeTableSummary(page);

  const heightChecked = await page.evaluate(() => {
    const h = [...document.querySelectorAll('[id^="SIZE_TITLE_"]')].find((e) => e.id === "SIZE_TITLE_身高(cm)");
    return !!h?.querySelector("input[type=checkbox]")?.checked;
  });
  if (!heightChecked) {
    await page.click('#SIZE_TITLE_身高\\(cm\\) .ecom-g-checkbox-wrapper');
    // 条件等待：身高列复选框变为已勾选（替代固定等 700ms）
    await page
      .waitForFunction(
        () => {
          const h = [...document.querySelectorAll('[id^="SIZE_TITLE_"]')].find((e) => e.id === "SIZE_TITLE_身高(cm)");
          return !!h?.querySelector("input[type=checkbox]")?.checked;
        },
        undefined,
        { timeout: 2000 }
      )
      .catch(() => {});
  }
  const rowSpec = Object.fromEntries((job.size_rows || []).map((r) => [r["尺码"], r]));
  let mismatches = [];
  for (let pass = 0; pass < 2; pass++) {
    mismatches = [];
    for (const size of expectedSizes) {
      const spec = rowSpec[size];
      if (!spec) {
        mismatches.push(`${size}:size_rows缺少该码`);
        continue;
      }
      const tasks = [
        [1, 0, String(spec["身高"]?.min ?? "")],
        [1, 1, String(spec["身高"]?.max ?? "")],
        [2, 0, String(spec["体重"]?.min ?? "")],
        [2, 1, String(spec["体重"]?.max ?? "")],
        [3, 0, ""],
        [4, 0, ""],
        [5, 0, ""],
        [6, 0, ""],
      ];
      for (const [tdIndex, inputIndex, want] of tasks) {
        const cur = await readSizeCell(page, size, tdIndex, inputIndex);
        if (cur === null) {
          mismatches.push(`${size}:td${tdIndex}:missing`);
          continue;
        }
        if (String(cur) === want) continue;
        const rect = await sizeCellRect(page, size, tdIndex, inputIndex);
        await typeIntoRect(page, rect, want);
        // 条件等待：该尺码单元格回读值等于目标值（替代固定等 180ms）
        await page
          .waitForFunction(
            ({ s, td, idx, w }) => {
              const table = [...document.querySelectorAll("table")].find((t) => t.innerText.includes("胸围(cm)"));
              if (!table) return false;
              const tr = [...table.querySelectorAll("tbody tr")].find((row) => {
                const inp = row.children[0]?.querySelector("input");
                return inp && inp.value.trim() === s;
              });
              if (!tr) return false;
              const inputs = [...(tr.children[td]?.querySelectorAll("input") || [])];
              const el = inputs[idx];
              return !!el && String(el.value) === w;
            },
            { s: size, td: tdIndex, idx: inputIndex, w: want },
            { timeout: 1200 }
          )
          .catch(() => {});
        const after = await readSizeCell(page, size, tdIndex, inputIndex);
        if (String(after) !== want) mismatches.push(`${size}:td${tdIndex}[${inputIndex}] want=${want} got=${after}`);
      }
    }
    if (!mismatches.length) break;
    // 第二轮重试前不再固定 sleep：下一轮会按单元格逐一重读、仅对不一致项重输
  }
  const finalRows = await sizeTableSummary(page);
  if (mismatches.length) {
    throw new Error("尺码表写入校验失败: " + JSON.stringify(mismatches) + " rows=" + JSON.stringify(finalRows));
  }
  console.log(JSON.stringify({ sizeRows: finalRows.map((r) => r.cells) }));
  await page.screenshot({ path: path.join(homeDir, "browser-checkpoints", `${styleKey}-fields.png`), fullPage: true }).catch(() => {});

  const saved = saveCheckpoint(homeDir, styleKey, {
    step: "fields_fixed",
    fields_fixed: true,
    color: colorVals,
    sizes: sizeVals,
    main34,
    size_rows: finalRows,
  });
  return {
    ok: true,
    step: "fields_fixed",
    style_key: styleKey,
    cleared,
    colorVals,
    sizeVals,
    main34,
    size_rows: finalRows,
    checkpoint: saved,
  };
}

if (globalThis.__DD_ARGS) {
  const out = await run(globalThis.__DD_ARGS);
  console.log(JSON.stringify(out));
}