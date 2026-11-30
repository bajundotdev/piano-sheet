import { role, type Role } from "../core/access";
import { api } from "./api";

/** Ask the server who this is. Without an answer it is a guest. */
export async function loadSession(): Promise<void> {
  try {
    role.set((await api<{ role: Role }>("/api/session")).role === "admin" ? "admin" : "guest");
  } catch {
    role.set("guest");
  }
}
