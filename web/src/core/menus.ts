// Menus: popovers placed under the button that opened them, or above it where there is no room.

function invokerOf(menu: HTMLElement, e?: ToggleEvent): HTMLElement | null {
  const src = (e as { source?: Element | null } | undefined)?.source;
  if (src instanceof HTMLElement) return src;
  return document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"][data-last]`)
    ?? document.querySelector<HTMLElement>(`[popovertarget="${menu.id}"]`);
}

function place(menu: HTMLElement, invoker: HTMLElement): boolean {
  const r = invoker.getBoundingClientRect();
  if (!r.width && !r.height) {
    menu.hidePopover();
    return false;
  }
  const m = menu.getBoundingClientRect();
  const above = r.top > innerHeight / 2;
  menu.style.left = `${Math.max(8, Math.min(r.left, innerWidth - m.width - 8))}px`;
  menu.style.top = `${above ? Math.max(8, r.top - m.height - 6) : Math.max(8, Math.min(r.bottom + 6, innerHeight - m.height - 8))}px`;
  return true;
}

export function initMenus(): void {
  document.addEventListener("toggle", (ev) => {
    const menu = ev.target as HTMLElement;
    if (!menu.matches?.(".menu[popover]")) return;
    const e = ev as ToggleEvent;
    const open = e.newState === "open";
    const invoker = invokerOf(menu, e);
    invoker?.setAttribute("aria-expanded", String(open));
    if (open && invoker && place(menu, invoker)) {
      menu.querySelector<HTMLElement>("button, a, input, select")?.focus({ preventScroll: true });
    }
  }, true);
  addEventListener("resize", () => {
    for (const menu of document.querySelectorAll<HTMLElement>(".menu:popover-open")) {
      const invoker = invokerOf(menu);
      if (invoker) place(menu, invoker);
    }
  });
  document.addEventListener("click", (e) => {
    const target = e.target as Element;
    const b = target.closest<HTMLElement>("[popovertarget]");
    if (b) {
      document.querySelectorAll("[popovertarget][data-last]").forEach((x) => x.removeAttribute("data-last"));
      b.dataset.last = "";
    }
    // Choosing something closes its menu; switches and lists stay open
    if (target.closest("a.menu-item, button.menu-item")) target.closest<HTMLElement>(".menu[popover]")?.hidePopover();
  }, true);
}

/** Open a menu that isn't declared in the page, at a button. */
export function openMenu(menu: HTMLElement, at: HTMLElement): void {
  menu.showPopover();
  place(menu, at);
  at.setAttribute("aria-expanded", "true");
  menu.addEventListener("toggle", (e) => {
    if ((e as ToggleEvent).newState === "closed") at.setAttribute("aria-expanded", "false");
  });
  menu.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
}
