# Servicio en internet

<https://micauce.vercel.app>. Es el mismo programa con `CAUCE_DEMO=1`. Ofrece dos entradas: una cuenta propia o una prueba sin cuenta.

**Antes de guardar datos reales de otras personas falta:** revisión legal del tratamiento de datos, copias automáticas de la base y borrado de cuenta desde la aplicación. Hoy el borrado lo hace a mano quien administra la base.

## Cuentas

- Usuario y contraseña de 12 caracteres o más. Sin correo: el acceso perdido se recupera con el código que aparece al registrarse.
- Cada cuenta abre hasta cinco empresas y agrega personas a ellas. Nadie ve empresas ajenas.
- La sesión se cierra tras 60 minutos sin uso.
- Las copias y el diagnóstico están cerrados para todos, porque abarcan todas las empresas. Cada persona descarga lo suyo en **Más › Conexiones y diagnóstico › Llevarte tu información**.
- Límites: 30 cuentas nuevas por hora en todo el servicio, 4 MB por archivo, 50 MB por empresa y 350 MB en total.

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

Borra en Vercel el proyecto `micauce` y la base `cauce-demo-db`. Eso borra también las cuentas y empresas reales: avisa antes para que cada persona descargue su información.
