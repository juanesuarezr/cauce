# Cauce

[![Comprobaciones](https://github.com/juanesuarezr/cauce/actions/workflows/ci.yml/badge.svg)](https://github.com/juanesuarezr/cauce/actions/workflows/ci.yml) [![Licencia AGPL-3.0](https://img.shields.io/badge/licencia-AGPL--3.0-00755a)](LICENSE)

Lleva proyectos, laboratorio, cobros, pagos y contabilidad en tu propio equipo, sin internet y en palabras claras.

Está pensado para firmas colombianas de ingeniería, ambiente y laboratorios de agua. English: [README.en.md](README.en.md).

![Hoy muestra lo pendiente y las cifras del mes](docs/capturas/hoy.png)

> **Versión 0.1, en revisión.** Úsala con los datos de práctica. No transmite a la DIAN, no mueve dinero y no trae tarifas vigentes. Antes de usarla con una empresa real, un contador debe validar las reglas y el flujo.

## Recorrido de cinco minutos

1. Abre Cauce y pulsa **Practicar con un ejemplo**.
2. En **Hoy**, pulsa **Crear › Registrar un gasto** y elige la factura de ejemplo.
3. Confirma el proyecto, adjunta la constancia de recibido y envía a revisión.
4. En **Ver como** cambia a **Marta, contabilidad**. Aprueba el gasto y abre su asiento.
5. Sube la misma factura otra vez. Cauce reconoce la copia y no crea otra deuda.

![Órdenes de laboratorio: quién paga cada trabajo](docs/capturas/orden.png)

## Instalar

Todavía no hay una descarga publicada. Quien mantiene el proyecto genera el paquete con `scripts/package`.

| Sistema | Paquete | Estado |
| --- | --- | --- |
| macOS 26, Apple Silicon | `.zip` con `Cauce.app`, sin firma | Historias completas probadas sobre el paquete |
| Windows 11, x64 | Instalador por usuario, sin firma | Se construye e historias probadas en la CI. El instalador, sin probar |
| Ubuntu 24.04, x64 | `.deb` | Se construye e historias probadas en la CI. Instalar el `.deb`, sin probar |
| Servidor con contenedores | `docker-compose.yml` | La CI lo levanta y responde por HTTPS. Sin uso real. [Guía](docs/servidor.md) |
| ChatGPT y Claude | `/mcp` en el servidor o la demo | Probado con Claude; ChatGPT sin probar. [Guía](docs/asistentes.md) |
| Servicio en Vercel, con cuentas o prueba | <https://micauce.vercel.app> | Publicado. Lee qué falta antes de usar datos reales. [Guía](docs/demo.md) |

macOS avisará que la aplicación no está firmada. Solo ábrela si la generó alguien de tu confianza y el archivo `.sha256` coincide.

Tus datos quedan en tu equipo, fuera del programa. Desinstalar no los borra. [Cómo recuperarlos](docs/recuperacion.md).

## Desarrollar

Necesitas [uv](https://docs.astral.sh/uv/) y Node 22.12 o posterior. En Windows usa los mismos nombres con `.ps1`.

```sh
scripts/demo      # la aplicación terminada, con datos aparte
scripts/dev       # API e interfaz con recarga
scripts/check     # estilo, tipos, migraciones, contrato y matriz
scripts/test      # todas las pruebas
scripts/package   # paquete de este sistema en dist/
```

Las pruebas del navegador piden una vez `cd apps/web && npx playwright install chromium webkit`.

## Qué está comprobado

- Los 32 escenarios del pliego y las 215 tareas tienen pruebas automáticas. La suite de dominio corre en SQLite y PostgreSQL 18.
- De las 215 tareas, 171 están verificadas y 44 esperan validación externa: un canal oficial o una regla que debe aprobar un profesional. El detalle está en [`spec/cobertura.json`](spec/cobertura.json).
- Con 10.000 documentos, 50.000 líneas de diario y 1.000 órdenes, ninguna consulta medida pasó de 120 ms en el percentil 95. [Medición](docs/desempeno.json).

## Qué falta

- Prueba con personas reales y con lector de pantalla. [Guion listo](docs/usabilidad.md).
- Conexión con facturación electrónica, bancos y operadores de planilla.
- Instalar los paquetes de Windows y Linux en equipos reales, y usar el servidor con un equipo.
- Firma de los instaladores.

El estado completo está en [docs/avance.md](docs/avance.md).

## Cómo está hecho

Un monolito Django con API REST y una interfaz React servida por el mismo programa. SQLite en el equipo, PostgreSQL en el servidor.

| Carpeta | Contenido |
| --- | --- |
| `apps/server/core` | Dinero, permisos, auditoría, numeración y trabajos |
| `apps/server/modules` | Archivos, libros, finanzas, proyectos, laboratorio, inventario, nómina, cumplimiento y tareas |
| `apps/web` | Interfaz |
| `apps/desktop` | Lanzador con ventana |
| `content/help` | Guías y glosario |
| `spec` | Tareas, escenarios y matriz de cobertura |

Las decisiones están en [`docs/adr`](docs/adr). Para agregar canales o reglas, lee [docs/extender.md](docs/extender.md).

## Seguridad y privacidad

Solo escucha en tu equipo. No tiene telemetría. Las copias van cifradas; la base en uso depende del cifrado de tu disco. Lee [docs/privacidad.md](docs/privacidad.md) y [SECURITY.md](SECURITY.md).

Puedes irte cuando quieras: **Más › Conexiones y diagnóstico › Llevarte tu información** entrega tablas CSV y los archivos originales.

## Licencia

Copyright (C) 2026 Juan Esteban Suarez. [AGPL-3.0](LICENSE), sin garantía.

- **Puedes** usarlo, estudiarlo, cambiarlo, compartirlo y cobrar por ello.
- **Debes** conservar los avisos y la licencia. Si entregas una versión modificada, o dejas que otros la usen por internet, debes ofrecerles su código completo con esta misma licencia.
- **No incluye** el nombre ni el logo de Cauce. Una versión modificada necesita otro nombre. Lee [NOTICE](NOTICE).

Este resumen no reemplaza la licencia. Consulta también los [avisos de terceros](THIRD_PARTY_NOTICES.md) y [cómo contribuir](CONTRIBUTING.md).
