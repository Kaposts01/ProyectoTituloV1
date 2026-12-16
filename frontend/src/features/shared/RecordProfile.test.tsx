import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { RecordFields, RecordHero, fieldGroup, statusTone } from "./RecordProfile";

afterEach(cleanup);

it("reparte los campos por grupo y ninguno se pierde, aunque sea nuevo", () => {
  expect(["id", "service_id", "uuid", "id_account"].map(fieldGroup)).toEqual(["ids", "ids", "ids", "ids"]);
  expect(["charge_date", "canceled_at", "anchor"].map(fieldGroup)).toEqual(["dates", "dates", "dates"]);
  const fields = ["id", "charge_date", "campo_nuevo"].map((field) => ({ key: field, field, label: field, value: `v-${field}` }));
  render(<RecordFields fields={fields} />);
  expect(within(screen.getByRole("region", { name: "Datos principales" })).getByText("v-campo_nuevo")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Fechas" })).getByText("v-charge_date")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Identificadores" })).getByText("v-id")).toBeTruthy();
});

it("no muestra tarjetas vacías", () => {
  render(<RecordFields fields={[{ key: "id", field: "id", label: "ID", value: "1" }]} />);
  expect(screen.getAllByRole("region")).toHaveLength(1);
});

it("muestra el monto cero y omite el monto ausente", () => {
  const { rerender } = render(<RecordHero eyebrow="X" heading="Cobro" icon="report" amount={0} currency="CLP" />);
  expect(screen.getByText("CLP $0")).toBeTruthy();
  rerender(<RecordHero eyebrow="X" heading="Cobro" icon="report" amount={null} />);
  expect(screen.queryByText("Monto")).toBeNull();
});

it("un estado desconocido queda neutro", () => {
  expect([statusTone("activa"), statusTone("rechazado"), statusTone("suspendida"), statusTone("algo-raro"), statusTone(null)]).toEqual(["ok", "off", "none", "none", "none"]);
});
