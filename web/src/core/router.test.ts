import { beforeEach, describe, expect, it, vi } from "vitest";

import { formatRoute, go, parseRoute, route } from "./router";

const id = "0123456789abcdef0123456789abcdef";

describe("addresses", () => {
  it("opens a score from the links there were before", () => expect(parseRoute(`#${id}`)).toEqual({ screen: "score", id }));
  it("knows the projects and what is looked for", () => expect(parseRoute("#/projects?find=o+holy%20night")).toEqual({ screen: "projects", find: "o holy night" }));
  it.each(["", "#", "#/", "#/nothing", "#nonsense", `#${id}0`, `#${id.toUpperCase()}`])("goes home from %j", (hash) => expect(parseRoute(hash)).toEqual({ screen: "home" }));
  it.each([{ screen: "home" }, { screen: "projects", find: "" }, { screen: "projects", find: "Ave & co? #1" }, { screen: "score", id }] as const)("reads back %j", (r) => expect(parseRoute(formatRoute(r))).toEqual(r));
});

describe("going somewhere", () => {
  const history = { pushState: vi.fn(), replaceState: vi.fn() };
  beforeEach(() => {
    vi.stubGlobal("history", history);
    vi.stubGlobal("location", { hash: "#/" });
    history.pushState.mockClear();
    history.replaceState.mockClear();
    route.set({ screen: "home" });
  });

  it("leaves a step to go back to, and tells who watches", () => {
    const seen = vi.fn();
    const stop = route.watch(seen);
    go({ screen: "projects", find: "" });
    expect(history.pushState).toHaveBeenCalledWith(null, "", "#/projects");
    expect(seen).toHaveBeenLastCalledWith({ screen: "projects", find: "" });
    stop();
  });
  it("leaves none while a search is typed", () => {
    go({ screen: "projects", find: "a" }, { replace: true });
    expect(history.pushState).not.toHaveBeenCalled();
    expect(history.replaceState).toHaveBeenCalledOnce();
  });
  it("does nothing where it is already", () => {
    const seen = vi.fn();
    const stop = route.watch(seen);
    seen.mockClear();
    go({ screen: "home" });
    expect(history.pushState).not.toHaveBeenCalled();
    expect(seen).not.toHaveBeenCalled();
    stop();
  });
});
