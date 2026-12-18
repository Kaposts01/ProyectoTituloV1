import type { ReactNode, Ref } from "react";
import { NavIcon, type IconName } from "../../components/sidebarIcons";
import { tryLabel } from "../../i18n/label";
import { money } from "../general/unifiedDisplay";

export type ChipTone = "ok" | "off" | "none";

/** Color de un estado del proveedor; lo que no se reconoce queda neutro. */
export function statusTone(value: unknown): ChipTone {
  return labelTone(typeof value === "string" ? tryLabel("status", value) ?? "" : "");
}

/** Color según el rótulo ya traducido. */
export function labelTone(text: string): ChipTone {
  if (/^(Activ|Vigente|Pagad|Aceptad|Cobrad|Exitos)/.test(text)) return "ok";
  if (/^(Impag|Fallid|Rechazad|No cobrad|Con error)/.test(text)) return "off";
  return "none";
}

/** Estado como etiqueta: punto + texto + color (nunca solo color). */
export function StatusChip({ tone, children }: { tone: ChipTone; children: ReactNode }) {
  return <span className={`member-chip member-chip-${tone}`}>{children}</span>;
}

/** Cabecera de una ficha: qué es, su estado, su monto y las acciones. */
export function RecordHero({ eyebrow, heading, headingRef, icon, status, amount, currency, children }: {
  eyebrow: string; heading: ReactNode; headingRef?: Ref<HTMLHeadingElement>; icon: IconName; status?: ReactNode;
  amount?: unknown; currency?: unknown; children?: ReactNode;
}) {
  const hasAmount = typeof amount === "number" || (typeof amount === "string" && amount.trim() !== "");
  return <header className="member-card record-hero">
    <span className="member-card-icon"><NavIcon name={icon} className="" /></span>
    <div className="record-hero-title"><p className="eyebrow">{eyebrow}</p><h1 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>{heading}</h1>{status ? <div className="record-hero-status">{status}</div> : null}</div>
    {hasAmount ? <p className="record-hero-amount"><span>Monto</span><strong className="mono">{money(amount as string | number, typeof currency === "string" ? currency : null)}</strong></p> : null}
    {children ? <div className="client-detail-actions">{children}</div> : null}
  </header>;
}

/** Tarjeta con encabezado para un grupo de datos o una tabla. */
export function RecordSection({ heading, hint, count, icon, tone, children }: {
  heading: string; hint?: string; count?: string; icon: IconName; tone?: "subscriptions" | "charges" | "transactions"; children: ReactNode;
}) {
  return <section className={`member-card record-section${tone ? ` member-card-${tone}` : ""}`} aria-label={heading}>
    <div className="member-card-head"><span className="member-card-icon"><NavIcon name={icon} className="" /></span>
      <div className="record-section-title"><h3>{heading}</h3>{hint ? <p>{hint}</p> : null}</div>
      {count ? <span className="member-count">{count}</span> : null}</div>
    <div className="record-section-body">{children}</div>
  </section>;
}

export type ProfileField = { key: string; field: string; label: string; value: ReactNode };
type Group = "main" | "dates" | "ids";

const GROUPS: { id: Group; heading: string; icon: IconName }[] = [
  { id: "main", heading: "Datos principales", icon: "report" },
  { id: "dates", heading: "Fechas", icon: "subscriptions" },
  { id: "ids", heading: "Identificadores", icon: "search" },
];
const DATE_FIELDS = new Set(["created", "updated", "anchor", "start", "end"]);

/** Grupo de un campo según su nombre: así un campo nuevo del proveedor siempre aparece en alguno. */
export function fieldGroup(field: string): Group {
  if (/(^|_)(id|ids|uuid)$/.test(field) || /^id_/.test(field)) return "ids";
  if (DATE_FIELDS.has(field) || /_(date|at)$/.test(field)) return "dates";
  return "main";
}

/** Datos de una ficha repartidos en tarjetas; los grupos sin datos no se muestran. */
export function RecordFields({ fields }: { fields: ProfileField[] }) {
  return <div className="record-cards">
    {GROUPS.map(({ id, heading, icon }) => {
      const items = fields.filter((item) => fieldGroup(item.field) === id);
      return items.length ? <RecordSection key={id} heading={heading} icon={icon}>
        <dl className="record-fields">{items.map((item) => <div key={item.key}><dt>{item.label}</dt><dd className={id === "main" ? undefined : "mono"}>{item.value}</dd></div>)}</dl>
      </RecordSection> : null;
    })}
  </div>;
}
