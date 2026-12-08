// The line under the title: composer, key, time, bars, how it was read and its markings.

import type { ScoreInfo } from "../services/types";

export function factsOf(info: ScoreInfo, o: { key: string | null; scan: boolean; expressive: boolean }): string[] {
  const facts: string[] = [];
  if (info.composer) facts.push(info.composer);
  if (o.key) facts.push(o.key);
  if (info.time) facts.push(info.time);
  if (info.measures) facts.push(`${info.measures} bars`);
  if (o.scan) facts.push("read from a scan");
  const markings = info.annotations?.filter(Boolean) ?? [];
  if (!o.expressive) {
    facts.push("straight tempo");
  } else if (markings.length) {
    const preview = markings.slice(0, 4).join(", ");
    facts.push(markings.length > 4 ? `${preview} +${markings.length - 4}` : preview);
  }
  return facts;
}
