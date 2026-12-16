import { useEffect, useRef } from "react";
import type { GeneralClient } from "../shared/types";
import type { GeneralClientDetail } from "./generalClientAdapter";
import { StatusText, canOpenRecordPath, channelText, detailPath } from "../general/unifiedDisplay";
import { Rut } from "../shared/RutCell";
import { NavIcon, type IconName } from "../../components/sidebarIcons";
import { tryLabel } from "../../i18n/label";

const SECTIONS: { key: "subscriptions" | "charges" | "transactions"; entity: "subscription" | "charge" | "payment"; heading: string; one: string; icon: IconName }[] = [
  { key: "subscriptions", entity: "subscription", heading: "Suscripciones", one: "suscripción", icon: "subscriptions" },
  { key: "charges", entity: "charge", heading: "Cobros", one: "cobro", icon: "report" },
  { key: "transactions", entity: "payment", heading: "Pagos", one: "pago", icon: "charges" },
];

/** Color del estado; el texto siempre va al lado (nunca solo color). Lo que no se reconoce queda neutro. */
function statusTone(value: string | null): "ok" | "off" | "none" {
  const text = value ? tryLabel("status", value) ?? "" : "";
  if (/^(Activ|Pagad|Cobrad|Exitos)/.test(text)) return "ok";
  if (/^(Impag|Fallid|Rechazad|Con error)/.test(text)) return "off";
  return "none";
}

export function MemberDetail({ member, detail, can, onOpenPath, onClose }: {
  member: GeneralClient | null; detail: GeneralClientDetail; can?: (permission: string) => boolean;
  onOpenPath?: (path: string) => void; onClose: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => { title.current?.focus(); }, [detail]);
  const channels = [...new Set([...detail.clients, ...detail.subscriptions, ...detail.charges, ...detail.transactions].map((item) => channelText(item.portal.toLowerCase())))];
  return <section className="record-detail member-detail" aria-labelledby="member-detail-title">
    <div className="member-card member-card-person">
      <div className="member-detail-heading">
        <span className="member-card-icon"><NavIcon name="profile" className="" /></span>
        <h2 id="member-detail-title" tabIndex={-1} ref={title}>{member?.name || "Ficha del socio"} <span className="sr-only">· identidad sin confirmar</span><span className="member-chip member-chip-identity" aria-hidden="true">Identidad sin confirmar</span></h2>
        <button type="button" className="secondary-button" onClick={onClose}>← Volver a socios</button>
      </div>
      <dl className="member-facts">
        <div><dt>Agrupado por RUT</dt><dd><Rut value={detail.rut} /></dd></div>
        <div><dt>Canales</dt><dd>{channels.join(" · ") || "—"}</dd></div>
      </dl>
      <details className="member-record-ids"><summary>Identificadores de cliente por canal</summary>
        {detail.clients.map((item) => <p key={`${item.portal}-${item.externalId}`}>{channelText(item.portal.toLowerCase())}: {item.externalId || "—"} · ID interno: {item.internalId || "—"}</p>)}
        {detail.clients.length === 0 ? <p>Sin registros relacionados.</p> : null}
      </details>
    </div>
    {SECTIONS.map(({ key, entity, heading, one, icon }) => {
      const items = detail[key];
      return <section key={key} className={`member-card member-related member-card-${key}`} aria-label={`${heading} del socio`}>
        <header className="member-card-head"><span className="member-card-icon"><NavIcon name={icon} className="" /></span><h3>{heading}</h3><span className="member-count mono">{items.length}</span></header>
        {items.length === 0 ? <p className="member-card-empty">Sin registros relacionados.</p> : <>
          <div className="table-wrap"><table><thead><tr><th>Canal</th><th>Estado</th><th className="num">Monto de origen</th><th>Detalle</th></tr></thead><tbody>
            {items.map((item) => {
              const path = detailPath(entity, item.portal.toLowerCase(), item.externalId);
              const allowed = path && can && canOpenRecordPath(path, can);
              return <tr key={`${item.portal}-${item.externalId}`}><td>{channelText(item.portal.toLowerCase())}</td><td><span className={`member-chip member-chip-${statusTone(item.status)}`}><StatusText value={item.status} /></span></td>
                <td className="num">{item.amount === null || item.amount === "" ? "—" : Number.isFinite(Number(item.amount)) ? Number(item.amount).toLocaleString("es-CL") : item.amount}</td>
                <td>{allowed && onOpenPath ? <button className="record-link" type="button" onClick={() => onOpenPath(path)}>{`Ver ${one}`}</button>
                  : <span className="muted-copy">{path ? "Sin acceso a la ficha del canal" : "Detalle no disponible"}</span>}
                  <details className="member-record-ids"><summary>Identificadores</summary><p>ID de origen: {item.externalId || "—"}<br />ID interno: {item.internalId || "—"}</p></details>
                </td></tr>;
            })}
          </tbody></table></div>
          {items.some((item) => item.amount !== null && item.amount !== "") ? <p className="member-card-note">Esta ficha no informa la moneda de los importes.</p> : null}
        </>}
      </section>;
    })}
  </section>;
}
