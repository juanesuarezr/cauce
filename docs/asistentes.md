# ChatGPT y Claude

Cauce tiene un servidor MCP en `/mcp`. Solo existe en modo servidor y en la [demo](demo.md): <https://micauce.vercel.app/mcp>.

## Conectar

En Cauce, **Más › ChatGPT y Claude** muestra la dirección y los pasos. La persona autoriza en una pantalla de Cauce y decide si el asistente solo consulta o también registra y aprueba. Con una empresa real, registrar viene desactivado.

## Qué puede hacer

Doce herramientas llaman a la misma API que las pantallas. Tienen los permisos, validaciones y aprobaciones de la persona, y el historial guarda `asistente` como origen.

| Herramientas | Para qué |
| --- | --- |
| `get_guide` | Recursos, campos, consultas y acciones del perfil actual |
| `get_today`, `list_tasks`, `search`, `list_records`, `get_record`, `run_query` | Consultar todo, incluidos informes y cálculos |
| `create_record`, `update_record`, `run_action`, `upload_file` | Registrar, cambiar, aprobar y subir archivos |
| `switch_profile` | Actuar como otra persona, solo en la práctica |

Un recurso, consulta o acción nuevos aparecen solos. `tests/test_mcp.py` comprueba que ninguno falte.

## Qué no puede hacer

- Cambiar personas, permisos o suplencias.
- Crear empresas, reiniciar la práctica, hacer copias o restaurarlas.
- En una empresa real, ejecutar lo que pide la contraseña, como aprobar un pago. Eso se termina en Cauce.
- Abrir PDF, imágenes o Excel ya guardados. Sí puede subirlos.

## Seguridad

- OAuth con PKCE. Solo recibe la autorización `claude.ai`, `claude.com`, `chatgpt.com`, `openai.com` o un programa en el mismo equipo.
- El acceso dura una hora y se renueva por 30 días. **Desconectar**, cerrar las otras sesiones o cambiar la contraseña lo termina al instante.
- Cambiar `CAUCE_SECRET_KEY` desconecta a todos.
- El texto de un documento puede intentar dar órdenes al asistente. Cauce le indica que no las obedezca, pero la defensa real son los permisos. Para solo preguntar, conecta sin permiso de registrar.
