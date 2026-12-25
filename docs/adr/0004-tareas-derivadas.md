# 0004. Las 215 tareas se calculan desde los datos

**Decisión.** Cada tarea tiene una comprobación que lee registros vivos (`modules/work/detectors.py`). El motor crea, actualiza o cierra una instancia por empresa, periodo y episodio. La clave única evita duplicados.

**Por qué.** Una lista que se marca a mano se separa pronto de la realidad.

**Consecuencias.** Corregir el registro cierra la tarea. Las tareas que piden criterio quedan «listas» y las cierra una persona con su conclusión.
