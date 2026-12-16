import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { MemberDetail } from "./MemberDetail";

afterEach(cleanup);

it("distingue cero de importes no informados y no inventa una moneda", () => {
  render(<MemberDetail member={null} can={() => false} onClose={() => {}} detail={{ rut: "11111111-1", clients: [], subscriptions: [], transactions: [],
    charges: ["0", "", null].map((amount, i) => ({ portal: "virtualpos1", externalId: `DEMO-${i}`, internalId: `DEMO-I${i}`, status: "pagado", amount })) }} />);
  const rows = within(screen.getByRole("region", { name: "Cobros del socio" })).getAllByRole("row");
  expect(within(rows[1]).getAllByRole("cell")[2]).toHaveTextContent("0");
  expect(within(rows[2]).getAllByRole("cell")[2]).toHaveTextContent("—");
  expect(within(rows[3]).getAllByRole("cell")[2]).toHaveTextContent("—");
  expect(screen.getByText("Esta ficha no informa la moneda de los importes.")).toBeTruthy();
  expect(screen.queryByText(/CLP/)).toBeNull();
});

it("muestra correo y teléfono sin repetir los que coinciden y el estado secundario de cada suscripción", () => {
  const client = (portal: string, email: string | null, phone: string | null) => ({ portal, externalId: portal, internalId: portal, status: null, amount: null, email, phone });
  render(<MemberDetail member={null} can={() => false} onClose={() => {}} detail={{ rut: "11111111-1", charges: [], transactions: [],
    clients: [client("Toku", "demo@example.test", "+56 9 1111 1111"), client("Payku", "DEMO@example.test", "911111111"), client("TCH", "otro@example.test", null)],
    subscriptions: [{ portal: "Toku", externalId: "DEMO-S", internalId: "DEMO-I", status: "ACTIVE", amount: null, secondaryStatus: "cobrable" }] }} />);
  expect(screen.getAllByRole("link", { name: /@example\.test/ }).map((link) => link.getAttribute("href"))).toEqual(["mailto:demo@example.test", "mailto:otro@example.test"]);
  expect(screen.getByText("Toku · Payku", { selector: "small" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "+56 9 1111 1111" })).toHaveAttribute("href", "tel:+56911111111");
  expect(within(screen.getByRole("region", { name: "Suscripciones del socio" })).getByText("Cobrable").className).toContain("badge-green");
});
