// dm20's bridge to pxl (crsolver/claude-pxl). Run by art/render.py as:
//   node [--permission ...] driver.mjs <pxl checkout> <job.json>
// It prints one JSON object on stdout and nothing else. It never writes outside job.out.
//
// job.mode "inspect": load job.file, report its palette, ramps and assets.
// job.mode "draw":    load job.base (the art file as it is) and job.file (the art file
//                     plus the new code, which starts at line job.code_line), build
//                     job.name, write <out>/<name>.png and <out>/<name>_preview.png.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

process.removeAllListeners("warning");
process.on("warning", () => {});

const [pxlDir, jobPath] = process.argv.slice(2);
const emit = (o) => { process.stdout.write(JSON.stringify(o)); };

let pxl;
try {
  pxl = await import(pathToFileURL(join(pxlDir, "src", "index.ts")).href);
} catch (e) {
  emit({ ok: false, stage: "pxl", error: `cannot load pxl from ${pxlDir}: ${e?.message ?? e}` });
  process.exit(0);
}
const { loadProject, writePng, preview, previewScale, wrap } = pxl;
const job = JSON.parse(readFileSync(jobPath, "utf8"));
const message = (e) => String(wrap(e).message ?? e);
const lineOf = (def) => Number(/:(\d+):\d+$/.exec(def.loc ?? "")?.[1] ?? 0);
const describe = (p) => p.order.map((n) => {
  const d = p.assets.get(n);
  return { name: n, kind: d.kind, line: lineOf(d), palette: d.pal.table() };
});

try {
  if (job.mode === "inspect") {
    const p = loadProject(job.file);
    emit({
      ok: true, palette: p.pal.table(), ramps: [...p.pal.ramps],
      assets: describe(p).map(({ palette, ...rest }) => rest), groups: [...p.groups.keys()],
    });
  } else {
    let existing = [];
    if (job.base) {
      let base;
      try { base = loadProject(job.base); } catch (e) {
        emit({ ok: false, stage: "art_file", error: message(e) });
        process.exit(0);
      }
      existing = [...base.order, ...base.groups.keys()];
    }
    let p;
    try { p = loadProject(job.file); } catch (e) {
      emit({ ok: false, stage: "code", error: message(e), existing });
      process.exit(0);
    }
    const added = describe(p).filter((a) => a.line >= job.code_line);
    if (!p.assets.has(job.name)) {
      emit({ ok: false, stage: "name", error: `the code does not define '${job.name}'`, existing, added });
      process.exit(0);
    }
    let built;
    try { built = p.build(job.name); } catch (e) {
      emit({ ok: false, stage: "build", error: message(e), existing, added });
      process.exit(0);
    }
    const img = built.img;
    writePng(join(job.out, job.name + ".png"), img);
    const scale = Math.max(1, Math.min(previewScale(img), Math.floor(1024 / img.w) || 1));
    writePng(join(job.out, job.name + "_preview.png"), preview(img, scale));
    emit({
      ok: true, w: img.w, h: img.h, kind: p.assets.get(job.name).kind, animated: !!built.anim,
      preview_scale: scale, existing, added,
    });
  }
} catch (e) {
  emit({ ok: false, stage: "driver", error: message(e) });
}
