import { labelOr, tryLabel } from "../../i18n/label";
import { parseRoute } from "../../routes";
import { resourcePermission } from "../../navigation";

/** General list access does not grant the provider-specific permission required by a record page. */
export function canOpenRecordPath(path: string, can: (permission: string) => boolean): boolean {
  const route = parseRoute(path);
  if (route?.kind === "record") return can(resourcePermission(route.source, route.resource));
  return route?.kind === "tchSubscription" && can("tch.suscripciones.view");
}

/** Rótulo del canal de una fila (`virtualpos1` -> «VirtualPOS 1»). */
export function channelText(channel: string | null | undefined): string {
  return tryLabel("channel", channel) ?? (channel || "—");
}

/**
 * Estado tal como lo informa el proveedor: traducido si el catálogo lo conoce (estados generales o de TCH); si no,
 * el texto crudo marcado con `data-raw-text` (excepción documentada del guardián de i18n).
 */
export function StatusText({ value }: { value: string | null | undefined }) {
  if (value === null || value === undefined || String(value).trim() === "") return <>—</>;
  const known = tryLabel("status", value) ?? tryLabel("tchStatus", value);
  return known ? <>{known}</> : <span className="mono" data-raw-text>{String(value).trim()}</span>;
}

const secondaryTone = (value: string | null | undefined) =>
  value === "cobrable" ? "green" : value === "incobrable" ? "orange" : value === "inactiva" ? "gray" : "blue";

/** Estado secundario de una suscripción (cobrable, incobrable, inactiva o nunca cobrada). */
export function SecondaryStatusBadge({ value }: { value: string | null | undefined }) {
  return value ? <span className={`badge badge-${secondaryTone(value)}`}>{labelOr("secondaryStatus", value, "—")}</span> : <>—</>;
}

export function money(amount: string | number | null | undefined, currency: string | null | undefined): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  const value = Number(amount);
  if (!Number.isFinite(value)) return String(amount);
  return `${currency ?? ""} $${value.toLocaleString("es-CL")}`.trim();
}

/** Format a calendar date without interpreting it as UTC or shifting its day. */
export const day = (value: string | null | undefined): string => {
  if (!value) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:$|T| )/.exec(value);
  return match ? `${match[3]}-${match[2]}-${match[1]}` : value;
};

/** Ruta de la ficha por canal (pantallas transitorias del «Detalle por canal»); null si no existe ficha. */
export function detailPath(entity: "subscription" | "charge" | "payment", channel: string, id: string | null | undefined): string | null {
  if (!id) return null;
  const enc = encodeURIComponent(id);
  if (channel.startsWith("virtualpos")) {
    return { subscription: `/virtualpos/suscripciones/${enc}`, charge: `/virtualpos/cargos/${enc}`, payment: `/virtualpos/transacciones/${enc}` }[entity];
  }
  if (channel === "toku") return { subscription: `/toku/suscripciones/${enc}`, charge: `/toku/deudas/${enc}`, payment: `/toku/transacciones/${enc}` }[entity];
  if (channel === "payku") return entity === "subscription" ? `/payku/suscripciones/${enc}` : entity === "payment" ? `/payku/transacciones/${enc}` : null;
  if (channel === "tch") return entity === "subscription" && /^\d+$/.test(id) ? `/tch/suscripciones/${id}` : null;
  return null;
}
