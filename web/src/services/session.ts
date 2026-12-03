import { role, signedIn, type Role } from "../core/access";
import { api } from "./api";

/** Ask the server who this is. Without an answer it is a guest. */
export async function loadSession(): Promise<void> {
  try {
    const who = await api<{ role: Role; signedIn?: boolean }>("/api/session");
    signedIn.set(who.signedIn === true);
    role.set(who.role === "admin" ? "admin" : "guest");
  } catch {
    role.set("guest");
  }
}
