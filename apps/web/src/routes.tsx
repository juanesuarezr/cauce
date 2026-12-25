import { createBrowserRouter, useParams } from "react-router";
import { ListPage, RecordPage } from "./ui/records";
import { Assistant } from "./screens/assistant";
import { AutomationsPage } from "./screens/automations";
import { BankLine, Banks } from "./screens/bank";
import { Connections } from "./screens/connect";
import { Books, Closing, Payroll, Taxes } from "./screens/books";
import { DocumentPage } from "./screens/document";
import { Inbox, TaskPage } from "./screens/inbox";
import { BillPage, InvoicePage, MoneyHome, PayablePage, PaymentPage } from "./screens/money";
import { NotFound, Shell } from "./screens/shell";
import { ReportPage, Reports } from "./screens/reports";
import { Backups, CompanySettings, More, People, SystemPage } from "./screens/settings";
import { Today } from "./screens/today";
import { ClaimPage, LabOrderPage, LabQuotePage, OfferPage, ProjectPage, WorkHome } from "./screens/work";

const id = () => useParams()["id"]!;
function GenericList() { return <ListPage resource={useParams()["resource"]!} />; }
function GenericRecord() { const p = useParams(); return <RecordPage key={p["id"]} resource={p["resource"]!} id={p["id"]!} />; }
const work = (resource: string) => () => <ListPage resource={resource} />;
const Offers = work("offers"), Projects = work("projects"), Claims = work("claims"), Orders = work("lab-orders"), Quotes = work("lab-quotes"), Receivable = work("invoices"), Payments = work("payments");

export const router = createBrowserRouter([
  {
    element: <Shell />,
    children: [
      { path: "/", element: <Today /> },
      { path: "/hoy", element: <Today /> },
      { path: "/pendientes", element: <Inbox /> },
      { path: "/pendientes/:id", Component: () => <TaskPage key={id()} id={id()} /> },
      { path: "/documentos/:id", Component: () => <DocumentPage key={id()} id={id()} /> },
      { path: "/trabajo", element: <WorkHome /> },
      { path: "/trabajo/ofertas", element: <Offers /> },
      { path: "/trabajo/ofertas/:id", Component: () => <OfferPage key={id()} id={id()} /> },
      { path: "/trabajo/proyectos", element: <Projects /> },
      { path: "/trabajo/proyectos/:id", Component: () => <ProjectPage key={id()} id={id()} /> },
      { path: "/trabajo/actas", element: <Claims /> },
      { path: "/trabajo/actas/:id", Component: () => <ClaimPage key={id()} id={id()} /> },
      { path: "/trabajo/ordenes", element: <Orders /> },
      { path: "/trabajo/ordenes/:id", Component: () => <LabOrderPage key={id()} id={id()} /> },
      { path: "/trabajo/cotizaciones", element: <Quotes /> },
      { path: "/trabajo/cotizaciones/:id", Component: () => <LabQuotePage key={id()} id={id()} /> },
      { path: "/dinero", element: <MoneyHome /> },
      { path: "/dinero/por-cobrar", element: <Receivable /> },
      { path: "/dinero/por-cobrar/:id", Component: () => <InvoicePage key={id()} id={id()} /> },
      { path: "/dinero/por-pagar", element: <PayablePage /> },
      { path: "/dinero/gastos/:id", Component: () => <BillPage key={id()} id={id()} /> },
      { path: "/dinero/pagos", element: <Payments /> },
      { path: "/dinero/pagos/:id", Component: () => <PaymentPage key={id()} id={id()} /> },
      { path: "/dinero/bancos", element: <Banks /> },
      { path: "/dinero/bancos/:id", Component: () => <BankLine key={id()} id={id()} /> },
      { path: "/informes", element: <Reports /> },
      { path: "/informes/:key", Component: () => { const k = useParams()["key"]!; return <ReportPage key={k} name={k} />; } },
      { path: "/cierre", element: <Closing /> },
      { path: "/nomina", element: <Payroll /> },
      { path: "/impuestos", element: <Taxes /> },
      { path: "/libros", element: <Books /> },
      { path: "/automatizaciones", element: <AutomationsPage /> },
      { path: "/preguntar", element: <Assistant /> },
      { path: "/mas", element: <More /> },
      { path: "/ajustes/empresa", element: <CompanySettings /> },
      { path: "/ajustes/personas", element: <People /> },
      { path: "/ajustes/copias", element: <Backups /> },
      { path: "/ajustes/sistema", element: <SystemPage /> },
      { path: "/ajustes/asistentes", element: <Connections /> },
      { path: "/r/:resource", element: <GenericList /> },
      { path: "/r/:resource/:id", element: <GenericRecord /> },
      { path: "*", element: <NotFound /> },
    ],
  },
]);
