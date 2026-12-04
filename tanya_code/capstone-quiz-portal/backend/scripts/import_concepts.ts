/**
 * Import the concept layer of the knowledge graph from Synapse_KG_Concepts.xlsx.
 *
 * Usage (from backend/):
 *   npx ts-node scripts/import_concepts.ts [path/to/Synapse_KG_Concepts.xlsx] [--apply-topic-edges]
 *
 * - Sheet 02_KG_Concepts  → Concept (upserted by concept_id; safe to re-run)
 * - Sheet 03_Prerequisite_Edges → ConceptPrerequisite (re-synced to the sheet)
 * - prisma/data/concept_topics.json says which portal Topic each concept is in
 *
 * It also reports the topic-level prerequisites implied by the concept graph
 * (a concept edge that crosses two topics implies a topic edge) next to the
 * hand-written TopicPrerequisite rows. With --apply-topic-edges the missing
 * implied edges are added; existing topic edges are never removed.
 */
import * as path from 'path';
import * as fs from 'fs';
import * as XLSX from 'xlsx';
import prisma from '../src/config/db';

const DEFAULT_XLSX = path.resolve(__dirname, '../../../../ananya_code/irt-bkt-engine/Synapse_KG_Concepts.xlsx');
const MAP_FILE = path.resolve(__dirname, '../prisma/data/concept_topics.json');

const clean = (v: unknown): string | null => {
  if (v === undefined || v === null) return null;
  const s = String(v).trim();
  return s === '' || s === '—' || s === '-' ? null : s;
};

function sheetRows(wb: XLSX.WorkBook, name: string): Record<string, unknown>[] {
  const ws = wb.Sheets[name];
  if (!ws) throw new Error(`Sheet "${name}" not found`);
  // Row 1 is a title; row 2 holds the column names.
  return XLSX.utils.sheet_to_json<Record<string, unknown>>(ws, { range: 1, defval: null });
}

async function main() {
  const args = process.argv.slice(2);
  const applyTopicEdges = args.includes('--apply-topic-edges');
  const xlsxPath = args.find(a => !a.startsWith('--')) || DEFAULT_XLSX;

  const wb = XLSX.readFile(xlsxPath);
  const conceptRows = sheetRows(wb, '02_KG_Concepts').filter(r => clean(r.concept_id));
  const edgeRows = sheetRows(wb, '03_Prerequisite_Edges').filter(r => clean(r.from_concept_id) && clean(r.to_concept_id));

  const map = JSON.parse(fs.readFileSync(MAP_FILE, 'utf8')) as { topics: Record<string, { topic: string; concepts: string[] }> };
  const topicNameOf = new Map<string, string>();
  for (const g of Object.values(map.topics)) for (const c of g.concepts) topicNameOf.set(c, g.topic);

  const topics = await prisma.topic.findMany({ select: { id: true, name: true } });
  const topicIdByName = new Map(topics.map(t => [t.name, t.id]));
  const topicNameById = new Map(topics.map(t => [t.id, t.name]));

  // ── Validate ──────────────────────────────────────────────────────────────
  const problems: string[] = [];
  const codes = new Set(conceptRows.map(r => clean(r.concept_id)!));
  for (const code of codes) {
    const tn = topicNameOf.get(code);
    if (!tn) problems.push(`${code}: not in concept_topics.json`);
    else if (!topicIdByName.has(tn)) problems.push(`${code}: topic "${tn}" not in the database`);
  }
  for (const e of edgeRows) {
    for (const c of [clean(e.from_concept_id)!, clean(e.to_concept_id)!]) {
      if (!codes.has(c)) problems.push(`edge ${e.from_concept_id}→${e.to_concept_id}: unknown concept ${c}`);
    }
  }
  if (problems.length) {
    console.error('Not imported:\n  ' + problems.join('\n  '));
    process.exit(1);
  }

  // The concept sheet's "prerequisites" column should agree with the edge sheet.
  const edgeSet = new Set(edgeRows.map(e => `${clean(e.from_concept_id)}→${clean(e.to_concept_id)}`));
  const columnSet = new Set<string>();
  for (const r of conceptRows) {
    for (const p of (clean(r.prerequisites) || '').split(/[,;|]/).map(x => x.trim()).filter(Boolean)) {
      columnSet.add(`${p}→${clean(r.concept_id)}`);
    }
  }
  const onlyInColumn = [...columnSet].filter(e => !edgeSet.has(e));
  const onlyInSheet = [...edgeSet].filter(e => !columnSet.has(e));

  // ── Concepts ──────────────────────────────────────────────────────────────
  const idByCode = new Map<string, string>();
  for (const r of conceptRows) {
    const code = clean(r.concept_id)!;
    const diff = Number(clean(r.difficulty_level));
    const data = {
      name: clean(r.concept_name) || code,
      topicId: topicIdByName.get(topicNameOf.get(code)!)!,
      ncertSection: clean(r.ncert_section),
      description: clean(r.description),
      formula: clean(r.formula),
      unit: clean(r.unit),
      bloomLevel: clean(r.bloom_level),
      difficultyLevel: Number.isFinite(diff) ? diff : null,
      conceptType: clean(r.concept_type),
      misconception: clean(r.misconception)
    };
    const c = await prisma.concept.upsert({ where: { code }, create: { code, ...data }, update: data });
    idByCode.set(code, c.id);
  }

  // ── Concept edges (re-synced to the sheet) ────────────────────────────────
  const conceptIds = [...idByCode.values()];
  await prisma.conceptPrerequisite.deleteMany({ where: { conceptId: { in: conceptIds } } });
  let edgeCount = 0;
  for (const e of edgeRows) {
    const strength = Number(clean(e.strength));
    await prisma.conceptPrerequisite.upsert({
      where: {
        conceptId_prerequisiteId: {
          conceptId: idByCode.get(clean(e.to_concept_id)!)!,
          prerequisiteId: idByCode.get(clean(e.from_concept_id)!)!
        }
      },
      create: {
        conceptId: idByCode.get(clean(e.to_concept_id)!)!,
        prerequisiteId: idByCode.get(clean(e.from_concept_id)!)!,
        strength: Number.isFinite(strength) ? strength : 1,
        note: clean(e.note)
      },
      update: {}
    });
    edgeCount++;
  }

  // ── Topic edges implied by the concept graph ──────────────────────────────
  const implied = new Map<string, string[]>(); // "fromTopicId→toTopicId" -> concept edges
  for (const e of edgeRows) {
    const from = topicIdByName.get(topicNameOf.get(clean(e.from_concept_id)!)!)!;
    const to = topicIdByName.get(topicNameOf.get(clean(e.to_concept_id)!)!)!;
    if (from === to) continue;
    const k = `${from}→${to}`;
    implied.set(k, [...(implied.get(k) || []), `${clean(e.from_concept_id)}→${clean(e.to_concept_id)}`]);
  }
  const existing = await prisma.topicPrerequisite.findMany({ select: { topicId: true, prerequisiteId: true } });
  const existingSet = new Set(existing.map(e => `${e.prerequisiteId}→${e.topicId}`));
  const fmt = (k: string) => k.split('→').map(id => topicNameById.get(id)).join('  →  ');

  const missing = [...implied.keys()].filter(k => !existingSet.has(k));
  const confirmed = [...implied.keys()].filter(k => existingSet.has(k));
  const conceptTopicIds = new Set([...idByCode.keys()].map(c => topicIdByName.get(topicNameOf.get(c)!)!));
  const unsupported = [...existingSet].filter(k => {
    const [a, b] = k.split('→');
    return conceptTopicIds.has(a) && conceptTopicIds.has(b) && !implied.has(k);
  });

  const dupes = edgeCount - edgeSet.size;
  console.log(`Imported ${conceptRows.length} concepts and ${edgeSet.size} concept prerequisite edges from ${path.basename(xlsxPath)}` +
    (dupes ? ` (${dupes} duplicate edge row${dupes > 1 ? 's' : ''} in the sheet ignored).` : '.'));
  if (onlyInColumn.length || onlyInSheet.length) {
    console.log(`\nWorkbook inconsistencies (edges sheet is what was imported):`);
    if (onlyInColumn.length) console.log(`  in the concepts' prerequisites column only: ${onlyInColumn.join(', ')}`);
    if (onlyInSheet.length) console.log(`  in the edges sheet only: ${onlyInSheet.join(', ')}`);
  }
  console.log(`\nTopic prerequisites implied by the concept graph:`);
  for (const k of confirmed) console.log(`  ✓ already present   ${fmt(k)}   [${implied.get(k)!.join(', ')}]`);
  for (const k of missing) console.log(`  + ${applyTopicEdges ? 'added          ' : 'missing        '}   ${fmt(k)}   [${implied.get(k)!.join(', ')}]`);
  for (const k of unsupported) console.log(`  ? hand-written, no concept edge supports it:   ${fmt(k)}`);

  if (applyTopicEdges) {
    for (const k of missing) {
      const [prerequisiteId, topicId] = k.split('→');
      await prisma.topicPrerequisite.create({ data: { topicId, prerequisiteId } });
    }
  } else if (missing.length) {
    console.log(`\nRe-run with --apply-topic-edges to add the ${missing.length} missing topic edge(s).`);
  }
}

main()
  .catch(err => { console.error(err); process.exit(1); })
  .finally(() => prisma.$disconnect());
