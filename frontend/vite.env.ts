export interface DevServerSettings {
  port: number;
  proxyTarget: string;
  allowedHosts: string[];
}

const HOST = /^(?:\.?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/;

/**
 * Resuelve puerto, destino del proxy y hosts permitidos a partir de variables VITE_* (no secretas).
 * VITE_ALLOWED_HOSTS: lista separada por comas de nombres extra (p. ej. el de la tailnet de Tailscale); `localhost`
 * siempre queda. Nombres con formato inválido se ignoran, y nunca se acepta "todos" (`true`).
 */
export function resolveDevServerSettings(env: Record<string, string | undefined>): DevServerSettings {
  const port = Number.parseInt(env.VITE_DEV_PORT ?? "", 10);
  return {
    port: Number.isInteger(port) && port > 0 && port < 65536 ? port : 5173,
    proxyTarget: env.VITE_API_PROXY_TARGET?.trim() || "http://127.0.0.1:8000",
    allowedHosts: [
      "localhost",
      ...(env.VITE_ALLOWED_HOSTS ?? "")
        .split(",")
        .map((h) => h.trim().toLowerCase().replace(/\.$/, ""))
        .filter((h) => h !== "localhost" && HOST.test(h)),
    ],
  };
}
