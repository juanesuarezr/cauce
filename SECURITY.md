# Seguridad

## Reportar una falla

[Repórtala en privado](https://github.com/juanesuarezr/cauce/security/advisories/new). No abras una incidencia ni un pull request público, y no incluyas datos reales.

Cuenta qué se puede lograr, los pasos para repetirlo y la versión. Lo mantiene una sola persona: no hay plazo garantizado ni recompensa. Si lo pides, tu nombre aparece en el aviso cuando se publique la corrección.

Prueba en tu propia copia con `scripts/demo`. En <https://micauce.vercel.app> no accedas a datos ajenos, no hagas pruebas de carga y no intentes interrumpir el servicio.

## Versiones con soporte

Solo la rama `main` y, cuando exista, la última versión publicada.

## Qué se protege

- La API exige sesión, permiso por capacidad y empresa, y token contra solicitudes ajenas.
- Las acciones de riesgo piden la contraseña de nuevo. Quien prepara un pago no lo aprueba.
- Cinco intentos fallidos detienen el ingreso diez minutos.
- Los archivos recibidos se validan por contenido y se entregan solo con permiso. Los XML se leen sin entidades externas.
- En el equipo personal el servicio escucha solo en `127.0.0.1`.

## Qué no se protege

- Un equipo sin contraseña o sin cifrado de disco.
- Cambios hechos directamente en la base por quien administra el equipo.
- El servidor de equipo publicado en internet: no se ha evaluado para ese uso.

No se ha hecho una auditoría externa.
