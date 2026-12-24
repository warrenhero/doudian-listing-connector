// 段 2 单进程串联：建品页(create) → 字段/规格/尺码表(fields) → 保存草稿并抓新草稿 ID(save)。
// 一次 ego-browser nodejs 调用内跑完三段，复用同一个 task/page，省掉两次进程启动、两次模块加载与重复 useTaskSpace；
// 三段脚本仍可单独运行用于断点续跑。
// 用法（Ego Browser）：
//   ego-browser nodejs -e "globalThis.__DD_ARGS={jobPath:'E:/.../job.json',space:'dd-wt26101392'}; await import('file:///.../scripts/draft/ego_flow.mjs')"
// 可选参数：
//   from: "create"（默认，全流程）| "fields"（已生成、从字段阶段续跑）
//   save: false 时只跑到字段阶段，不点保存草稿
import { run as runCreate } from "./ego_create.mjs";
import { run as runFields } from "./ego_fields.mjs";
import { run as runSave } from "./ego_save.mjs";

export async function run(args = {}) {
  const from = args.from || "create";
  const t0 = Date.now();
  const steps_ms = {};
  let create = null;

  if (from === "create") {
    const t = Date.now();
    create = await runCreate(args);
    steps_ms.create = Date.now() - t;
    console.log(JSON.stringify({ flow: "create_done", style_key: create.style_key, ms: steps_ms.create }));
  }

  const tFields = Date.now();
  const fields = await runFields(args);
  steps_ms.fields = Date.now() - tFields;
  console.log(JSON.stringify({ flow: "fields_done", style_key: fields.style_key, ms: steps_ms.fields }));

  if (args.save === false) {
    steps_ms.total = Date.now() - t0;
    return { ok: true, step: "fields_fixed", style_key: fields.style_key, steps_ms, create, fields };
  }

  const tSave = Date.now();
  const save = await runSave(args);
  steps_ms.save = Date.now() - tSave;
  steps_ms.total = Date.now() - t0;
  console.log(JSON.stringify({ flow: "save_done", style_key: save.style_key, draft_id: save.draft_id, ms: steps_ms.save }));
  return {
    ok: true,
    step: "draft_saved",
    style_key: save.style_key,
    draft_id: save.draft_id,
    candidates: save.candidates,
    steps_ms,
    create,
    fields,
    save,
  };
}

if (globalThis.__DD_ARGS) {
  const out = await run(globalThis.__DD_ARGS);
  console.log(JSON.stringify(out));
}