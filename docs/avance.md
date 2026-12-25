# Avance

Corte: 25 de diciembre de 2026, versión 0.1.0 sin publicar.

## Fases

| Fase | Estado | Evidencia |
| --- | --- | --- |
| 0. Base | Lista | `test_desktop.py`, `test_e23`, `test_first_account_needs_the_launcher` |
| 1. Primera victoria | Lista | `test_first_demo_survives_restart`, `e2e/gasto.spec.ts` |
| 2. Proyecto y recaudo | Lista | E04 a E08, `e2e/cobro.spec.ts` |
| 3. Laboratorio | Lista | E09 a E15 y E20, `e2e/laboratorio.spec.ts` |
| 4. Operación financiera | Lista | E17 a E22, E25, E32, `test_workflows.py` |
| 5. Nómina y cumplimiento | Lista con reglas de práctica | E16, E24, `test_payroll_month`. Las reglas reales las valida un profesional |
| 6. Operación ampliada | Lista sin canales reales | E22, consorcios, automatizaciones, asistente local, simulador |
| 7. Distribución | Parcial | macOS probado; Windows, Linux y servidor probados en la CI, no en equipos reales |

## Pruebas ejecutadas

| Prueba | Resultado |
| --- | --- |
| Dominio y tareas en SQLite | 328 pasan |
| Dominio y tareas en PostgreSQL 18 | Pasan en la CI |
| Componentes de la interfaz | 29 pasan |
| Historias en navegador, con axe y red externa bloqueada | 14 pasan: 11 en Chromium y 3 en WebKit |
| Las historias sobre `Cauce.app` | 11 pasan en Chromium, en un Mac. En GitHub se lanzan a mano antes de publicar una versión: Actions › Comprobaciones › Run workflow |
| Conexión MCP publicada | El cliente MCP oficial autoriza y consulta. Claude registró y aprobó una factura de ejemplo. ChatGPT sin probar |
| Demo publicada, emulando iPhone 13 y Pixel 7 | Entrar, registrar una factura, recargar, ver tareas y cambiar de perfil. Sin errores |
| Recorrido de todas las pantallas a 1440, 1024, 768, 390 y 360 | Sin fallas de axe ni desbordes. A 1440 o 390, con los nueve perfiles |
| Rendimiento, 10.000 documentos | Todas las metas cumplidas. [Datos](desempeno.json) |
| Dependencias | npm sin avisos. Python: CVE-2026-137940 de Pillow, sin arreglo publicado, en una función que Cauce no usa |

## Plataformas

| Plataforma | Instala | Historias | Actualiza y restaura | Firma |
| --- | --- | --- | --- | --- |
| macOS 26, Apple Silicon | Probado desde la carpeta de compilación | Automáticas | Automáticas desde el código | No |
| Windows x64 | Sin probar | Automáticas en la CI, Windows Server 2025 | Sin probar | No |
| Ubuntu 24.04 x64 | Sin probar | Automáticas en la CI | Sin probar | No |
| Demo en Vercel | Publicada | Automáticas, en vivo | No aplica | No aplica |
| Servidor con contenedores | La CI lo levanta y responde por HTTPS | Sin probar | Paso de SQLite a PostgreSQL ensayado | No aplica |

## Las 215 tareas

`scripts/cobertura.py` contrasta cada fila con el código. 171 verificadas y 44 con `external_validation_required`. «Verificada» exige tres pruebas: la tarea aparece con el problema, desaparece al resolverlo y la operación que la resuelve funciona por la API. No equivale a una validación contable ni jurídica.

## Pendiente y quién lo destraba

| Pendiente | Mientras tanto | Lo destraba |
| --- | --- | --- |
| Reglas fiscales y laborales vigentes | Las de práctica calculan solo en la práctica | Un contador o abogado, regla por regla |
| Facturación y nómina electrónica, bancos, PILA | Se hacen afuera y se registran con soporte | Habilitación y credenciales de prueba |
| Prueba con cinco personas y lector de pantalla | Hay [guion](usabilidad.md) y pruebas automáticas | Participantes |
| Instaladores de Windows y Linux, servidor en uso | La CI los construye y prueba el programa | Equipos reales |
| Ventana del lanzador revisada a ojo | Arranque, segunda apertura y cierre probados por proceso | Abrir la app en un Mac |
| Firma y publicación | `.sha256` por paquete | Certificados de quien mantiene |
| Revisión legal de datos personales | [Inventario](privacidad.md) | Un abogado |
