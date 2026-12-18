import { useState } from "react";
import { friendlyError, getJson } from "../../api";
import { labelOr, tryLabel } from "../../i18n/label";
import { text } from "../shared/utils";
import { rutText } from "../shared/rut";
import { day } from "../general/unifiedDisplay";
import { clpOrDash } from "./format";
import { LabelChip, RecoveryEmpty, RecoveryField, RecoveryFilters, RecoveryResults, RecoveryViews } from "./RecoveryLayout";
import {
  CHANNEL_RECOVERY, EMPTY_CHANNEL_FILTERS, EMPTY_REASON_TEXT, channelListPath, visibleColumns,
  type ChannelFilters, type ChannelView, type ReadOnlyChannel, type RecoveryColumn,
} from "./channelRecoveryViews";

type Row = Record<string, unknown>;
type Page = { items: Row[]; total: number; offset: number; limit: number; empty_reason?: string | null; pii_included?: boolean };

const PAGE_SIZE = 50;
const REASONS: { value: string; label: string }[] = [
  { value: "blocked_card", label: "Tarjeta bloqueada" },
  { value: "expired_card", label: "Tarjeta vencida" },
  { value: "streak", label: "Racha de cuotas impagas" },
];

function money(row: Row, key: string): string {
  const value = row[key];
  if (row.currency === "UF" && value !== null && value !== undefined && value !== "") {
    const n = Number(value);
    return Number.isFinite(n) ? `${n.toLocaleString("es-CL", { maximumFractionDigits: 4 })} UF` : "—";
  }
  return clpOrDash(value);
}

function cell(row: Row, column: RecoveryColumn): { content: string; mono: boolean } {
  const value = row[column.key];
  switch (column.kind) {
    case "money": return { content: money(row, column.key), mono: true };
    case "status": return { content: labelOr("status", value, "—"), mono: false };
    case "tchStatus": return { content: tryLabel("tchStatus", value) ?? labelOr("status", value, "—"), mono: false };
    case "recoverableReason": return { content: labelOr("recoverableReason", value, "—"), mono: false };
    case "rut": return { content: rutText(value), mono: true };
    case "date": return { content: day(text(value, "—")), mono: true };
    case "id": case "number":
      return { content: typeof value === "number" ? value.toLocaleString("es-CL") : text(value, "—"), mono: true };
    default: return { content: text(value, "—"), mono: false };
  }
}

/** Pestaña de solo lectura del recuperador general (Toku, TCH o Payku). */
export function ChannelRecoveryPanel({ channel }: { channel: ReadOnlyChannel }) {
  const config = CHANNEL_RECOVERY[channel];
  const [view, setView] = useState<ChannelView>(config.views[0]);
  const [filters, setFilters] = useState<ChannelFilters>(EMPTY_CHANNEL_FILTERS);
  const [applied, setApplied] = useState<{ view: ChannelView; filters: ChannelFilters } | null>(null);
  const [page, setPage] = useState<Page | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const setFilter = (key: keyof ChannelFilters, value: string) => setFilters((current) => ({ ...current, [key]: value }));

  async function load(offset = 0, state = { view, filters }) {
    setLoading(true);
    setError(null);
    try {
      setPage(await getJson<Page>(channelListPath(state.view, state.filters, offset, PAGE_SIZE)));
      setApplied(state);
    } catch (err) {
      setError(friendlyError(err, "No se pudieron cargar los registros de recuperación."));
    } finally {
      setLoading(false);
    }
  }

  const activeCount = [view.dateLabels && filters.dateFrom, view.dateLabels && filters.dateTo, view.reasonFilter && filters.reason].filter(Boolean).length;
  const shown = applied?.view ?? view;
  const columns = visibleColumns(shown, page?.pii_included);
  const emptyText = page?.empty_reason ? EMPTY_REASON_TEXT[page.empty_reason] ?? "Sin registros." : "Sin registros para los filtros seleccionados.";

  return (
    <section aria-label={`Recuperador ${config.label}`}>
      <section className="panel recovery-search" aria-label="Búsqueda">
        <RecoveryViews label={`Vistas de ${config.label}`} options={config.views} value={view.id}
          onChange={(id) => { setView(config.views.find((item) => item.id === id) ?? config.views[0]); setPage(null); setApplied(null); setError(null); }} hint={config.notice} />
        {config.coverageWarning ? <p className="recovery-warning" role="note"><strong>{config.coverageWarning}</strong></p> : null}
        <RecoveryFilters loading={loading} onSearch={() => void load(0)} activeCount={activeCount} onClear={() => setFilters(EMPTY_CHANNEL_FILTERS)}>
          {view.dateLabels ? <>
            <RecoveryField label={view.dateLabels.from}><input type="date" value={filters.dateFrom} onChange={(event) => setFilter("dateFrom", event.target.value)} /></RecoveryField>
            <RecoveryField label={view.dateLabels.to}><input type="date" value={filters.dateTo} onChange={(event) => setFilter("dateTo", event.target.value)} /></RecoveryField>
          </> : null}
          {view.reasonFilter ? (
            <RecoveryField label="Motivo">
              <select value={filters.reason} onChange={(event) => setFilter("reason", event.target.value)}>
                <option value="">Todos los motivos</option>
                {REASONS.map((reason) => <option key={reason.value} value={reason.value}>{reason.label}</option>)}
              </select>
            </RecoveryField>
          ) : null}
        </RecoveryFilters>
      </section>
      {error ? <p className="error-message" role="alert">{error}</p> : null}
      {page && applied ? (
        <RecoveryResults label={shown.label} total={page.total} offset={page.offset} limit={page.limit} shown={page.items.length} loading={loading} onOffset={(next) => void load(next, applied)}>
          {page.items.length === 0 ? <RecoveryEmpty heading="Sin registros">{emptyText}</RecoveryEmpty> : <div className="table-wrap"><table>
            <thead><tr>{columns.map((column) => <th key={column.key} className={column.kind === "money" || column.kind === "number" ? "num" : undefined}>{column.header}</th>)}</tr></thead>
            <tbody>
              {page.items.map((row, index) => (
                <tr key={`${String(row.charge_id ?? row.subscription_id ?? "")}-${index}`}>
                  {columns.map((column) => {
                    const { content, mono } = cell(row, column);
                    const numeric = column.kind === "money" || column.kind === "number";
                    return <td key={column.key} className={mono ? `mono${numeric ? " num" : ""}` : undefined} data-raw-text={column.kind === "reason" ? true : undefined}>
                      {column.kind === "status" || column.kind === "tchStatus" ? <LabelChip label={content} /> : content}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table></div>}
        </RecoveryResults>
      ) : !loading && !error ? <RecoveryEmpty heading="Aún no hay una búsqueda">Agrega filtros si los necesitas y pulsa «Buscar» para ver los registros de {shown.label.toLowerCase()}.</RecoveryEmpty> : null}
    </section>
  );
}
