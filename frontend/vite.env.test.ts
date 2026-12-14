import { describe, expect, it } from "vitest";
import { resolveDevServerSettings } from "./vite.env.ts";

describe("resolveDevServerSettings", () => {
  it("usa los valores por defecto de produccion", () => {
    expect(resolveDevServerSettings({})).toEqual({ port: 5173, proxyTarget: "http://127.0.0.1:8000", allowedHosts: ["localhost"] });
  });
  it("aplica la configuracion de sandbox", () => {
    expect(resolveDevServerSettings({ VITE_API_PROXY_TARGET: "http://127.0.0.1:8001", VITE_DEV_PORT: "5174" }))
      .toEqual({ port: 5174, proxyTarget: "http://127.0.0.1:8001", allowedHosts: ["localhost"] });
  });
  it("ignora puertos invalidos", () => {
    expect(resolveDevServerSettings({ VITE_DEV_PORT: "abc" }).port).toBe(5173);
    expect(resolveDevServerSettings({ VITE_DEV_PORT: "99999" }).port).toBe(5173);
  });
  it("agrega hosts extra validos y descarta los invalidos", () => {
    expect(resolveDevServerSettings({ VITE_ALLOWED_HOSTS: " Equipo.tailnet-1.ts.net. ,localhost,,true,*,a b,-x.com" }).allowedHosts)
      .toEqual(["localhost", "equipo.tailnet-1.ts.net", "true"]);
  });
});
