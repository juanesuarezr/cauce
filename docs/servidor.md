# Servidor para un equipo

**Estado: preparado, sin probar.** La configuración se escribió pero el servicio de contenedores no estaba activo en el equipo de construcción. La CI la levanta y la comprueba.

## Instalar

1. Instala Docker con Compose en el servidor.
2. Copia `.env.example` como `.env` y completa las dos claves.
3. Ejecuta `docker compose up --build --detach --wait`.
4. Crea la primera cuenta y guarda el código que aparece:
   `docker compose exec app python apps/server/manage.py primera_cuenta usuario "Nombre"`
5. Abre `https://localhost:8443`.

Al inicio solo responde en el servidor. Para tu red, cambia `CAUCE_HOST` y `CAUCE_BIND` en `.env`. El certificado es interno: instala en cada equipo la autoridad de Caddy o cambia `deploy/Caddyfile` por tu dominio. No lo publiques en internet sin una revisión de seguridad.

## Copias

```sh
docker compose exec -e CAUCE_BACKUP_PASSWORD app python apps/server/manage.py backup create
```

La copia queda en el volumen `datos`, carpeta `backups`. Llévala a otro equipo y pruébala con `backup verify`.

## Pasar del escritorio al servidor

Una copia del escritorio es de SQLite y el servidor usa PostgreSQL. Cauce no mezcla motores al restaurar. Haz el paso con el escritorio cerrado y conserva su copia.

1. En el escritorio crea y comprueba una copia. Anota el total del balance de prueba.
2. Restaura esa copia en una carpeta aparte de trabajo.
3. Con esa carpeta en `CAUCE_DATA_DIR`, ejecuta `manage.py dumpdata --natural-foreign --exclude contenttypes --exclude auth.permission --exclude sessions --output datos.json`.
4. En el servidor vacío ejecuta `manage.py loaddata datos.json` y copia la carpeta `files` al volumen `datos`.
5. Compara el balance de prueba y el conteo de documentos. Si difieren, no uses el servidor.

Ensayado el 25 de diciembre de 2026 con la empresa de práctica: 429 registros, mismos conteos por tabla y mismos saldos en PostgreSQL 18. No se ha probado con una empresa grande. Ensáyalo primero con tu copia.
