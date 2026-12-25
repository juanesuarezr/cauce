import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import { AppProvider } from "../app";
import type { Field } from "../types";
import { Dialog, Problem, Table } from "./base";
import { RecordForm } from "./form";

const FIELDS = [
  { key: "name", label: "Nombre", type: "text", required: true, editable: true, help: "" },
  { key: "amount", label: "Valor", type: "money", required: true, editable: true, help: "" },
] as Field[];
const session = { authenticated: true, idle_minutes: 30, user: { name: "Diana", detail_level: "guided" }, companies: [] };

function inApp(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}><MemoryRouter>
      <AppProvider orgId="1" session={session as never} choose={() => {}} waiting={() => <p>Abriendo</p>}>{children}</AppProvider>
    </MemoryRouter></QueryClientProvider>,
  );
}
const narrow = (yes: boolean) => vi.stubGlobal("matchMedia", () => ({ matches: yes, addEventListener() {}, removeEventListener() {} }));

beforeEach(() => {
  narrow(false);
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ org: { id: "1", name: "Prueba", mode: "practice" }, me: { caps: [], roles: [] }, resources: {}, people: [], personas: [] }), { status: 200 }));
});

it("lleva al primer campo por corregir y no envía nada", async () => {
  const send = vi.fn();
  inApp(<RecordForm fields={FIELDS} submit="Guardar" onSubmit={send} />);
  await userEvent.type(await screen.findByLabelText(/Nombre/), "Peajes");
  await userEvent.type(screen.getByLabelText(/Valor/), "mucho");
  await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
  await waitFor(() => expect(screen.getByLabelText(/Valor/)).toHaveFocus());
  expect(screen.getByLabelText(/Valor/)).toBeInvalid();
  expect(send).not.toHaveBeenCalled();
});

it("reintentar lo mismo usa la misma clave; cambiar el contenido usa otra", async () => {
  const keys: string[] = [];
  const send = vi.fn(async (_: unknown, key: string) => { keys.push(key); throw new ApiError(0, "offline", "Cauce no responde. Lo que escribiste sigue aquí.", {}, "", "", true); });
  inApp(<RecordForm fields={FIELDS} submit="Guardar" onSubmit={send} />);
  await userEvent.type(await screen.findByLabelText(/Nombre/), "Peajes");
  await userEvent.type(screen.getByLabelText(/Valor/), "20.000");
  const save = screen.getByRole("button", { name: "Guardar" });
  await userEvent.click(save);
  expect(await screen.findByText(/Lo que escribiste sigue aquí/)).toBeVisible();
  expect(screen.getByLabelText(/Nombre/)).toHaveValue("Peajes");
  await userEvent.click(save);
  await userEvent.type(screen.getByLabelText(/Nombre/), " ida");
  await userEvent.click(save);
  await waitFor(() => expect(keys).toHaveLength(3));
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[0]);
  expect(send.mock.calls[0]![0]).toMatchObject({ amount: "20000" });
});

const TABLE = <Table rows={[{ n: "FV-1", v: "$10" }]} id={(r) => r.n} caption="Facturas"
  columns={[{ key: "n", label: "Número", render: (r) => r.n }, { key: "d", label: "Fecha", render: () => "ayer" }, { key: "v", label: "Valor", money: true, render: (r) => r.v }]} />;

it("en el teléfono cada fila conserva nombre y valor a la vista", () => {
  narrow(true);
  render(TABLE);
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.getByText("FV-1")).toBeVisible();
  expect(screen.getByText("$10")).toBeVisible();
  expect(screen.getByText("Ver detalle")).toBeVisible();
});
it("en el teléfono el estado queda a la vista y lo demás dentro del detalle", () => {
  narrow(true);
  render(<Table rows={[1]} id={String} caption="Gastos" columns={[{ key: "n", label: "Número", render: () => "FV-1" }, { key: "s", label: "Estado", brief: true, render: () => "Borrador" }, { key: "o", label: "Origen", render: () => "Correo" }]} />);
  expect(screen.getByText("Borrador").closest("details")).toBeNull();
  expect(screen.getByText("Correo").closest("details")).not.toBeNull();
});
it("en pantalla ancha es una tabla con encabezados", () => {
  render(TABLE);
  expect(screen.getByRole("rowheader", { name: "FV-1" })).toBeVisible();
  expect(screen.getAllByRole("columnheader")).toHaveLength(3);
});

it("un error dice qué hacer y separa el identificador de soporte", () => {
  render(<Problem error={new ApiError(500, "internal_error", "No pudimos completar esta acción.", {}, "Intenta de nuevo.", "abc123", true)} retry={() => {}} />);
  expect(screen.getByText(/Intenta de nuevo/)).toBeVisible();
  expect(screen.getByText(/abc123/)).toBeInTheDocument();
  expect(screen.getByRole("button")).toBeEnabled();
});

it("un diálogo tiene nombre y se puede cerrar", async () => {
  const close = vi.fn();
  render(<Dialog title="Confirmar pago" onClose={close}><p>Contenido</p></Dialog>);
  expect(screen.getByRole("dialog", { name: "Confirmar pago" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: /Cerrar/ }));
  expect(close).toHaveBeenCalled();
});
