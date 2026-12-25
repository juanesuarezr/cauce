# Servicio en internet

<https://micauce.vercel.app>. Es el mismo programa con `CAUCE_DEMO=1`. Ofrece dos entradas: una cuenta propia o una prueba sin cuenta.

**Antes de guardar datos reales de otras personas falta:** revisión legal del tratamiento de datos.

## Cuentas

- Usuario y contraseña de 12 caracteres o más. Sin correo: el acceso perdido se recupera con el código que aparece al registrarse.
- Cada cuenta abre hasta cinco empresas y agrega personas a ellas. Nadie ve empresas ajenas.
- La sesión se cierra tras 60 minutos sin uso.
- Las copias y el diagnóstico están cerrados para todos, porque abarcan todas las empresas. Cada persona descarga lo suyo en **Más › Conexiones y diagnóstico › Llevarte tu información**.
- Límites: 30 cuentas nuevas por hora en todo el servicio, 4 MB por archivo, 50 MB por empresa y 350 MB en total.

- Cada persona borra su cuenta en **Más › Personas y permisos › Borrar mi cuenta**. Las empresas donde está sola se borran con ella. Las compartidas siguen, si queda alguien que administre los accesos.

## Copias diarias

Cada día a las 3 a. m. el servicio guarda todas las tablas en un archivo cifrado, en un almacén privado de Vercel aparte de la base. Conserva hasta 14, dentro de 800 MB. A las 9:30 a. m. una comprobación de GitHub confirma que hay una copia reciente; si no la hay, intenta hacerla y avisa por correo cuando falla.

El servidor solo tiene la llave que cierra. La que abre está en un archivo de quien administra: **sin ella las copias no sirven**. Guárdala también fuera del computador.

```sh
vercel blob list --prefix copias/                             # ver las copias
vercel blob get copias/FECHA.cauceweb --access private --output copia.cauceweb
python apps/server/manage.py copia_web comprobar LLAVE copia.cauceweb
```

Para recuperar el servicio: crea una base PostgreSQL vacía, apunta `DATABASE_URL` a ella, ejecuta `manage.py migrate` y luego `manage.py copia_web restaurar LLAVE copia.cauceweb`. Usa el mismo código con el que se hizo la copia. Todo o nada: si algo no coincide, la base queda como estaba.

## Prueba sin cuenta

- Cada visitante recibe una empresa ficticia que se borra a los tres días.
- Hay tres empresas preparadas para que la entrada tome cerca de un segundo. Sin reserva toma unos 10.
- Límites: 60 entradas por hora y 200 empresas vivas.
- **Crear cuenta** empieza de cero: lo hecho en la prueba no se traslada.

Las dos se pueden usar desde ChatGPT o Claude con `https://micauce.vercel.app/mcp`. [Guía](asistentes.md). Los buscadores tienen la instrucción de no mostrar el sitio.

## Publicar un cambio

```sh
vercel deploy --prod
```

`scripts/vercel-build` compila la interfaz y aplica las migraciones. Si cambian las dependencias, regenera la lista:

```sh
uv export --frozen --no-dev --extra server --no-hashes --no-emit-project -o api/requirements.txt
```

## Retirarlo

Borra en Vercel el proyecto `micauce`, la base `cauce-demo-db` y el almacén `cauce-copias`. Eso borra también las cuentas y empresas reales: avisa antes para que cada persona descargue su información.
