# 0001. Un solo programa con SQLite en el equipo y PostgreSQL en el servidor

**Decisión.** Un monolito Django sirve la API y la interfaz compilada. En el escritorio corre en un proceso con Waitress y un hilo de trabajos sobre SQLite. En el servidor, los mismos módulos corren con PostgreSQL y un proceso de trabajos aparte.

**Por qué.** Quien instala no debe mantener servicios. Una sola base de código evita reglas contables duplicadas.

**Consecuencias.** SQLite admite una escritura a la vez. Cada operación toma un turno por empresa, igual en ambos motores. La suite completa se ejecuta en los dos.
