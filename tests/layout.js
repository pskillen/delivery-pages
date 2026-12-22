// Run inside the page, on records as the browser gets them. Returns every layout rule that is broken.
async ([records, columns]) => {
  const { arrange } = await import("./layout.js");
  const wrong = [];
  for (const d of records) for (const all of [false, true]) {
    const say = (text) => wrong.push(`${d.delivery}: ${text}`);
    const opened = all ? Object.fromEntries(d.phases.flatMap((p) => [[p.id, true], [`${p.id}:done`, true]])) : {};
    const plan = arrange(d, opened, columns);
    const shown = plan.rows.flatMap((row) => row.lines.flat());
    if (shown.length !== d.phases.length || new Set(shown).size !== shown.length) say("a phase is missing or repeated");
    const place = new Map(plan.rows.flatMap((row, n) => row.lines.flat().map((p) => [p.id, n])));
    for (const s of d.steps) for (const a of s.after) {
      const other = d.steps.find((x) => x.id === a).phase;
      if (other !== s.phase && place.get(other) >= place.get(s.phase)) say(`${s.phase} isn't below ${other}`);
    }
    for (const line of plan.rows.flatMap((row) => row.lines)) {
      if (line.reduce((sum, p) => sum + p.width, 0) > columns) say("too many abreast in a line of phases");
      if (columns === 2 && line.length > 1 && line.some((p) => p.form === "open")) say("an open phase shares a line");
    }
    for (const p of shown.filter((p) => p.form === "open")) {
      const steps = d.steps.filter((s) => s.phase === p.id);
      const keys = p.rows.flat().map((b) => b.key);
      const folded = p.rows.flat().find((b) => b.done)?.done ?? 0;
      if (keys.length + folded - (folded ? 1 : 0) !== steps.length) say(`${p.id} loses a step`);
      if (folded && folded <= 3) say(`${p.id} folds ${folded}`);
      if (p.rows.some((row) => row.length > columns)) say(`${p.id} has too many abreast`);
      const row = new Map(p.rows.flatMap((r, n) => r.map((b) => [b.key, n])));
      const drawn = [...p.routes.near, ...p.routes.far.flatMap((bundle) => bundle.links)];
      for (const [a, b] of p.routes.near) if (row.get(b) - row.get(a) !== 1) say("a near arrow isn't near");
      for (const [a, b] of drawn) if (row.get(b) <= row.get(a)) say("an arrow points up");
      const reaches = (a, b) => drawn.some(([x, y]) => x === a && (y === b || reaches(y, b)));
      for (const s of steps) for (const a of s.after) {
        if (row.has(s.id) && row.has(a) && !reaches(a, s.id)) say(`no way from ${a} to ${s.id}`);
      }
    }
  }
  return wrong;
}
