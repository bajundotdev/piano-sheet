// Which screen is shown. It is in the address, so Back, a refresh and a link to a score work.

import { signal } from "./signal";

export type Route =
  | { screen: "home" }
  | { screen: "projects"; find: string }
  | { screen: "score"; id: string };

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, "");
  if (/^[0-9a-f]{32}$/.test(path)) return { screen: "score", id: path };
  const [name, query = ""] = path.split("?", 2);
  if (name === "/projects") return { screen: "projects", find: new URLSearchParams(query).get("find") ?? "" };
  return { screen: "home" };
}

export function formatRoute(route: Route): string {
  if (route.screen === "score") return `#${route.id}`;
  if (route.screen === "projects") return route.find ? `#/projects?${new URLSearchParams({ find: route.find })}` : "#/projects";
  return "#/";
}

export const route = signal<Route>({ screen: "home" });

/** Show a screen. `replace` doesn't leave a step to go back to. */
export function go(next: Route, { replace = false } = {}): void {
  const hash = formatRoute(next);
  if (hash !== formatRoute(route.get()) || hash !== (location.hash || "#/")) {
    history[replace ? "replaceState" : "pushState"](null, "", hash);
  }
  if (hash !== formatRoute(route.get())) route.set(next);
}

export function initRouter(): void {
  const read = () => {
    const next = parseRoute(location.hash);
    if (formatRoute(next) !== formatRoute(route.get())) route.set(next);
  };
  addEventListener("hashchange", read);
  addEventListener("popstate", read);
  read();
}
