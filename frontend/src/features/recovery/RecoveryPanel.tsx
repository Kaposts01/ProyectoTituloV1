import { useState } from "react";
import { downloadFile, friendlyError, getJson, postJson } from "../../api";
import type { RecoveryResponse, RecoveryRow } from "../shared/types";
import { recoveryNestedValue, recoveryRowKey, recoveryValue } from "../shared/utils";
import { useEnabledChannels } from "../shared/environment";
import { RECOVERY_CHANNELS, enabledAccounts, type RecoveryChannelId } from "./recoveryChannels";
import { labelOr } from "../../i18n/label";
import { RecoveryEmpty, RecoveryField, RecoveryFilters, RecoveryResults, RecoveryViews } from "./RecoveryLayout";
import { RecoveryTable } from "./RecoveryTable";
import {
  EMPTY_FILTERS, canExport, exportTarget, filtersToParams, listPath, tabAcceptsFilters,
  type RecoveryFilterValues, type RecoveryGroup, type RecoveryQueryState, type RecoveryTab,
} from "./recoveryQuery";

const TAB_LABELS: Record<RecoveryTab, string> = { cancelled: "Socios cancelados", retry: "Cargos reintentables", history: "Historial de reintentos", card: "Tarjetas por vencer" };
const TAB_HINTS: Record<RecoveryTab, string> = {
  cancelled: "Suscripciones que dejaron de cobrarse, para volver a contactar al socio.",
  retry: "Cobros rechazados que se pueden volver a intentar.",
  history: "Reintentos ya solicitados y su resultado.",
  card: "Socios que necesitan cambiar su tarjeta: genera el enlace y envíaselo.",
};
const GROUP_LABELS: Record<RecoveryGroup, string> = { inactiva: "Inactivas", incobrable: "Incobrables", nunca_cobrado: "Nunca cobrado" };
const SECONDARY_LABELS: Record<string, string> = { inactiva: "Inactiva", incobrable: "Incobrable", nunca_cobrado: "Nunca cobrado", cobrable: "Cobrable" };
const PAGE_SIZE = 50;

type Props = {
  channel: RecoveryChannelId;
  can: (permission: string) => boolean;
  /** Dentro del recuperador general: sin `<main>` ni título propios (los pone la página). */
  embedded?: boolean;
};

export function RecoveryPanel({ channel, can, embedded = false }: Props) {
  const config = RECOVERY_CHANNELS[channel];
  const { enabled: enabledChannels } = useEnabledChannels();
  const accounts = enabledAccounts(config.accounts, enabledChannels);
  const [tab, setTab] = useState<RecoveryTab>("cancelled");
  const [group, setGroup] = useState<RecoveryGroup>("inactiva");
  const [filters, setFilters] = useState<RecoveryFilterValues>(EMPTY_FILTERS);
  // Query that produced the rows on screen; export and the table headers use it so they match the data.
  const [applied, setApplied] = useState<RecoveryQueryState | null>(null);
  const [rows, setRows] = useState<RecoveryResponse | null>(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cardLink, setCardLink] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const setFilter = (key: keyof RecoveryFilterValues, value: string) => setFilters((current) => ({ ...current, [key]: value }));
  const resetResults = () => { setRows(null); setApplied(null); setOffset(0); setSelected(new Set()); setError(null); setNotice(null); setCardLink(null); };
  const showExport = Boolean(rows && applied && exportTarget(applied) && canExport(can));

  async function load(nextOffset = 0, state: RecoveryQueryState = { tab, group, filters }) {
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const data = await getJson<RecoveryResponse>(listPath(state, nextOffset, PAGE_SIZE));
      setRows(data);
      setApplied(state);
      setOffset(nextOffset);
      setSelected(new Set());
    } catch (err) {
      setError(friendlyError(err, "No se pudieron cargar los registros de recuperación."));
    } finally {
      setLoading(false);
    }
  }

  async function retryMany() {
    if (selected.size === 0 || submitting) return;
    const items = (rows?.items ?? []).filter((item) => selected.has(recoveryRowKey(item))).flatMap((item) => {
      const source = recoveryValue(item, "source");
      const externalId = recoveryValue(item, "external_id", "id");
      return source && externalId ? [{ source: String(source), external_id: String(externalId) }] : [];
    });
    if (items.length === 0) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const result = await postJson<{ succeeded: number }>("/api/v1/recovery/retries", { items });
      const failed = items.length - result.succeeded;
      setNotice(`Reintentos solicitados: ${result.succeeded} exitosos y ${failed} fallidos.`);
      await load(offset, applied ?? undefined);
    } catch (err) {
      setError(friendlyError(err, "No se pudieron solicitar los reintentos."));
    } finally {
      setSubmitting(false);
    }
  }

  async function retryOne(item: RecoveryRow) {
    const source = recoveryValue(item, "source");
    const externalId = recoveryValue(item, "external_id", "id");
    if (!source || !externalId || submitting) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const result = await postJson<{ succeeded: number }>("/api/v1/recovery/retries", { items: [{ source: String(source), external_id: String(externalId) }] });
      setNotice(`Reintento del cargo ${String(externalId)}: ${result.succeeded} exitoso y ${1 - result.succeeded} fallido.`);
      await load(offset, applied ?? undefined);
    } catch (err) {
      setError(friendlyError(err, "No se pudo solicitar el reintento."));
    } finally {
      setSubmitting(false);
    }
  }

  async function exportCsv() {
    const target = applied ? exportTarget(applied) : null;
    if (!target) return;
    setError(null);
    try {
      await downloadFile(target.path, target.filename);
    } catch (err) {
      setError(friendlyError(err, "No se pudo descargar la exportación."));
    }
  }

  async function createCardLink(item: RecoveryRow) {
    const subscriptionId = recoveryValue(item, "subscription_id", "id") ?? recoveryNestedValue(item, "subscription", "id", "external_id");
    if (!subscriptionId || submitting) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    setCardLink(null);
    try {
      const source = recoveryValue(item, "source") ?? "virtualpos1";
      const result = await postJson<Record<string, unknown>>(`/api/v1/recovery/card-change-links/${encodeURIComponent(String(subscriptionId))}?source=${encodeURIComponent(String(source))}`);
      const url = recoveryValue(result, "url", "link", "card_change_url");
      setCardLink(typeof url === "string" ? url : null);
      setNotice(url ? "Enlace de cambio de tarjeta generado." : "Se solicitó el enlace de cambio de tarjeta.");
    } catch (err) {
      setError(friendlyError(err, "No se pudo generar el enlace de cambio de tarjeta."));
    } finally {
      setSubmitting(false);
    }
  }

  const dateLabelFrom = tab === "cancelled" && group === "inactiva" ? "Canceladas desde" : tab === "cancelled" ? "Inicio desde" : "Desde";
  const dateLabelTo = tab === "cancelled" && group === "inactiva" ? "Canceladas hasta" : tab === "cancelled" ? "Inicio hasta" : "Hasta";
  const showRejectionFilters = tab === "retry" || tab === "card";
  // Solo cuentan los filtros que esta vista envía al backend.
  const activeCount = [...filtersToParams(tab, group, filters).keys()].filter((key) => key !== "group" && key !== "bucket").length;

  const body = (
    <>
      <section className="panel recovery-search" aria-label="Búsqueda">
        <RecoveryViews label="Vistas de recuperación" options={(Object.keys(TAB_LABELS) as RecoveryTab[]).map((id) => ({ id, label: TAB_LABELS[id] }))}
          value={tab} onChange={(key) => { setTab(key); resetResults(); }} hint={TAB_HINTS[tab]} />
        {tab === "cancelled" ? (
          <RecoveryViews small label="Grupo de socios" options={(Object.keys(GROUP_LABELS) as RecoveryGroup[]).map((id) => ({ id, label: GROUP_LABELS[id] }))}
            value={group} onChange={(key) => { setGroup(key); setRows(null); setApplied(null); setOffset(0); setError(null); }} />
        ) : null}
        <RecoveryFilters loading={loading} onSearch={() => void load(0)} activeCount={activeCount} onClear={() => setFilters(EMPTY_FILTERS)}>
          {tab !== "card" ? <>
            <RecoveryField label={dateLabelFrom}><input type="date" value={filters.dateFrom} onChange={(event) => setFilter("dateFrom", event.target.value)} /></RecoveryField>
            <RecoveryField label={dateLabelTo}><input type="date" value={filters.dateTo} onChange={(event) => setFilter("dateTo", event.target.value)} /></RecoveryField>
          </> : null}
          {showRejectionFilters ? <>
            <RecoveryField label="Rechazo desde"><input type="date" value={filters.rejectedFrom} onChange={(event) => setFilter("rejectedFrom", event.target.value)} /></RecoveryField>
            <RecoveryField label="Rechazo hasta"><input type="date" value={filters.rejectedTo} onChange={(event) => setFilter("rejectedTo", event.target.value)} /></RecoveryField>
          </> : null}
          {tabAcceptsFilters(tab) ? <>
            <RecoveryField label="Cuenta">
              <select value={filters.account} onChange={(event) => setFilter("account", event.target.value)}>
                <option value="">Todas las cuentas</option>
                {accounts.map((account) => <option key={account.value} value={account.value}>{labelOr("channel", account.value, account.label)}</option>)}
              </select>
            </RecoveryField>
          </> : null}
          {showRejectionFilters ? <>
            <RecoveryField label="Estado secundario">
              <select value={filters.secondaryStatus} onChange={(event) => setFilter("secondaryStatus", event.target.value)}>
                <option value="">Todos los estados</option>
                {Object.entries(SECONDARY_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </RecoveryField>
            <RecoveryField label="Código de rechazo"><input className="mono" type="text" maxLength={100} placeholder="Ej.: -8" value={filters.rejectionCode} onChange={(event) => setFilter("rejectionCode", event.target.value)} /></RecoveryField>
          </> : null}
          {tabAcceptsFilters(tab) ? <>
            <RecoveryField label="Monto mínimo"><input className="mono" type="number" min="0" inputMode="numeric" placeholder="Sin mínimo" value={filters.minAmount} onChange={(event) => setFilter("minAmount", event.target.value)} /></RecoveryField>
            <RecoveryField label="Monto máximo"><input className="mono" type="number" min="0" inputMode="numeric" placeholder="Sin máximo" value={filters.maxAmount} onChange={(event) => setFilter("maxAmount", event.target.value)} /></RecoveryField>
          </> : null}
        </RecoveryFilters>
      </section>
      {error ? <p className="error-message" role="alert">{error}</p> : null}
      {notice ? <p className="success-message" role="status">{notice}</p> : null}
      {cardLink ? <p className="success-message">Enlace: <a href={cardLink} target="_blank" rel="noreferrer">Abrir cambio de tarjeta</a></p> : null}
      {rows && applied ? (
        <RecoveryResults label={applied.tab === "cancelled" ? `${TAB_LABELS.cancelled} · ${GROUP_LABELS[applied.group]}` : TAB_LABELS[applied.tab]}
          total={rows.total} offset={offset} limit={rows.limit} shown={rows.items.length} loading={loading} onOffset={(next) => void load(next, applied)}
          actions={<>
            {tab === "retry" && selected.size > 0 && can(config.retryPermission) ? <button type="button" className="primary-button" onClick={() => void retryMany()} disabled={submitting}>{submitting ? "Solicitando..." : `Reintentar seleccionados (${selected.size})`}</button> : null}
            {showExport ? <button type="button" className="secondary-button" onClick={() => void exportCsv()}>Exportar CSV (<span className="mono">{rows.total.toLocaleString("es-CL")}</span> filas)</button> : null}
          </>}
          note={showExport ? <>{can("export.pii") ? "El archivo contiene datos personales (RUT, nombre, correo y teléfono)." : "El archivo no incluye datos personales: exportarlos requiere el permiso de exportar datos personales."} La exportación queda registrada en la auditoría.</> : null}>
          <RecoveryTable
            tab={applied.tab} group={applied.group} items={rows.items} selected={selected} submitting={submitting}
            canRetry={can(config.retryPermission)} canChangeCard={can(config.cardChangePermission)}
            onToggle={(key, checked) => setSelected((current) => { const next = new Set(current); if (checked) next.add(key); else next.delete(key); return next; })}
            onToggleAll={(checked) => setSelected(checked ? new Set(rows.items.map(recoveryRowKey)) : new Set())}
            onRetry={(item) => void retryOne(item)} onCardLink={(item) => void createCardLink(item)}
          />
        </RecoveryResults>
      ) : !loading && !error ? <RecoveryEmpty heading="Aún no hay una búsqueda">Elige la vista, agrega filtros si los necesitas y pulsa «Buscar» para ver los registros.</RecoveryEmpty> : null}
    </>
  );

  if (embedded) return <section aria-label={`Recuperador ${config.label}`}>{body}</section>;
  return (
    <main className="app-shell recovery-page">
      <div className="topbar">
        <div>
          <p className="eyebrow">{config.label}</p>
          <h1>{config.title}</h1>
        </div>
      </div>
      {body}
    </main>
  );
}
