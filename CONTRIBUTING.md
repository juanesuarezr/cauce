# Contribuir

Cualquiera puede proponer un cambio. Solo @juanesuarezr lo aprueba y lo integra.

1. Abre una incidencia y describe el problema de la persona, no solo el código.
2. Prepara tu copia: `scripts/check` instala lo necesario y comprueba que todo está en orden.
3. Escribe primero la prueba que falla. Un caso de negocio va en `tests/test_workflows.py`; una comprobación de tarea, en `tests/test_tasks.py`.
4. Si cambias la API, ejecuta `scripts/contrato`. Si cambias una tarea, actualiza `spec/cobertura.json`.
5. Ejecuta `scripts/check` y `scripts/test` antes de enviar.
6. Haz un fork, trabaja en una rama y firma cada commit con `git commit -s`.
7. Abre un pull request hacia `main`. La primera vez, las pruebas esperan a que se autorice su ejecución.

Un cambio se integra cuando pasan las comprobaciones y se resuelven los comentarios. Para algo grande, espera respuesta en la incidencia antes de escribir código. Una falla de seguridad se reporta [en privado](SECURITY.md).

## Reglas del proyecto

- Código en inglés. Interfaz, ayuda y errores en español colombiano, en frases cortas y tratando de «tú».
- El servidor decide. La interfaz no repite reglas contables.
- El dinero nunca pasa por un número binario.
- Un documento confirmado se corrige con otro. No se edita ni se borra.
- Solo datos inventados. Usa dominios `example.invalid`.
- Una regla fiscal o laboral necesita fuente oficial, vigencia y casos de prueba.
- Una dependencia nueva necesita una razón y una licencia compatible con AGPL-3.0.

## Estados de la matriz

| Estado | Significa |
| --- | --- |
| `pending` | No existe |
| `partial` | Funciona una parte; la nota dice cuál falta |
| `implemented` | Existe y se prueba la detección, no la operación completa |
| `verified` | Hay prueba de la detección, de que se cierra y de la operación que la resuelve |
| `external_validation_required` | Lo local está probado; falta un canal oficial o el criterio de un profesional |

## Licencia de tu aporte

Conservas tus derechos de autor y publicas tu aporte con la licencia AGPL-3.0 del proyecto. La línea `Signed-off-by` que agrega `git commit -s` declara que tienes derecho a hacerlo, según el [Developer Certificate of Origin 1.1](https://developercertificate.org/). No envíes código de tu empleador ni de otro proyecto sin permiso.
