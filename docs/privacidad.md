# Datos personales y protección

Cauce no envía datos a sus autores. No tiene analítica ni telemetría. En el equipo personal solo escucha en `127.0.0.1`.

**Pendiente:** una persona abogada debe revisar este inventario frente a la Ley 1581 de 2012 y sus normas reglamentarias antes de usarlo como política de tratamiento.

El [servicio en internet](demo.md) es distinto: guarda en un servidor en la nube lo que escriba cada persona. Las pruebas sin cuenta se borran a los tres días; las cuentas permanecen hasta que su dueño las borre en **Más › Personas y permisos**. Lo borrado sigue unos 14 días en las copias cifradas del servicio. En una empresa compartida, el historial conserva el nombre de quien hizo cada acción.

En un servidor, cada persona puede conectar [ChatGPT o Claude](asistentes.md). Lo que el asistente consulte sale de Cauce hacia su proveedor. Requiere la autorización de esa persona, que puede retirarla cuando quiera. En el equipo personal esa puerta no existe.

## Inventario

| Datos | Para qué | Quién los ve | Conservación |
| --- | --- | --- | --- |
| Usuario, nombre, contraseña cifrada en un solo sentido | Entrar y saber quién hizo qué | La persona y quien administra permisos | Mientras exista la cuenta |
| Terceros: nombre, NIT, correo, teléfono | Facturar, comprar, pagar | Perfiles con acceso a terceros | Según las normas contables |
| Cuentas bancarias de terceros | Preparar pagos | Tesorería, gerencia, contabilidad y administración ven solo los últimos dígitos | Se conserva cada versión |
| Contrato, salario, afiliaciones y novedades | Nómina | Talento humano, contabilidad y gerencia | Según las normas laborales |
| Nota de salud de una incapacidad | Recobro | Se guarda, pero no aparece en pantallas, listas ni informes | Evita escribir diagnósticos |
| Historial: persona, hora, acción, motivo | Control y auditoría | Contabilidad, gerencia y auditoría | No se edita ni se borra |

## Consultar, corregir o exportar

- **Consultar:** busca a la persona en **Más › Terceros**.
- **Corregir:** edita el registro. El historial guarda el cambio.
- **Exportar todo:** **Más › Conexiones y diagnóstico › Llevarte tu información** entrega tablas CSV y los archivos originales.
- **Borrar:** un registro con efecto contable se anula, no se borra.

## Qué protege y qué no

- Las copias van cifradas con AES-GCM y una clave derivada con Scrypt.
- La base y los archivos en uso **no** están cifrados por Cauce. Activa FileVault, BitLocker o LUKS y usa una cuenta del sistema por persona.
- La copia automática guarda una clave derivada junto a los datos para trabajar sola. Quien ya tiene esa carpeta puede abrir esas copias. Quien solo tiene la copia no puede.
- Quien administra el equipo o la base puede alterar los datos por fuera. El historial no lo impide.
- El reporte de diagnóstico se revisa antes de compartirlo. No incluye documentos, nombres ni cuentas.
