// What can be done, by name: a shortcut, a button and the list of shortcuts are the same command.

export interface Command {
  id: string;
  title: string;
  group: string;
  /** As KeyboardEvent.key or .code; letters in lower case, with "shift+" before if Shift is needed. */
  keys?: string[];
  /** Shown instead of the keys. */
  hint?: string;
  when?: () => boolean;
  run?: () => void;
}

const commands = new Map<string, Command>();

export function register(...list: Command[]): void {
  for (const c of list) {
    if (commands.has(c.id)) throw new Error(`Two commands are called ${c.id}`);
    commands.set(c.id, c);
  }
}

export const allCommands = (): Command[] => [...commands.values()];

export function run(id: string): boolean {
  const c = commands.get(id);
  if (!c?.run || (c.when && !c.when())) return false;
  c.run();
  return true;
}

export interface KeyPress {
  key: string;
  code: string;
  shiftKey: boolean;
}

/** The command a key press means now, if any. */
export function commandFor(e: KeyPress): Command | undefined {
  const names = [e.key.length === 1 ? e.key.toLowerCase() : e.key, e.code];
  if (e.shiftKey) names.push(...names.map((n) => `shift+${n}`));
  return allCommands().find((c) => c.run && c.keys?.some((k) => names.includes(k)) && (!c.when || c.when()));
}

const typing = "textarea, input, select, [contenteditable], dialog, [popover]";

export function initShortcuts(): void {
  addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || (e.target as Element).closest(typing)) return;
    const c = commandFor(e);
    if (!c?.run) return;
    e.preventDefault();
    c.run();
  });
}

const NAMES: Record<string, string> = { Space: "Space", ArrowRight: "→", ArrowLeft: "←", Escape: "Esc" };

export const keyLabel = (key: string): string => {
  const shift = key.startsWith("shift+");
  const plain = shift ? key.slice(6) : key;
  return `${shift ? "Shift " : ""}${NAMES[plain] ?? (plain.length === 1 ? plain.toUpperCase() : plain)}`;
};
