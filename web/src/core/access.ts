// Who is at the page. The server decides and enforces it; here it only says what to show. Until it is known, a guest.

import { signal } from "./signal";

export type Role = "admin" | "guest";
export const role = signal<Role>("guest");
export const isAdmin = (): boolean => role.get() === "admin";

// index.html marks what is for one of them: [data-admin], [data-guest]
role.watch((r) => {
  if (typeof document !== "undefined") document.documentElement.dataset.role = r;
});
