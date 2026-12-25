# Agregar un canal externo o una regla

## Un canal externo

1. Crea una clase en `apps/server/integrations/` que herede de `Adapter` en `base.py`. Declara solo lo que el canal hace de verdad.
2. Lanza `NoAnswer` si no llegó respuesta. El sistema guarda «Resultado desconocido» y espera una consulta.
3. Usa la clave de idempotencia recibida en cada envío.
4. Regístrala en `integrations/__init__.py`.
5. Copia los casos del simulador en `tests/test_scenarios.py`: respuesta tardía, repetida y rechazada.

Las llamadas ocurren fuera de la transacción. Las credenciales van en el almacén del sistema o en variables de entorno, nunca en la base ni en Git. Prueba en un ambiente de habilitación autorizado.

## Una regla regional

Las reglas viven en la base de cada empresa. `rules/co/` contiene ejemplos ficticios para la práctica.

1. En **Más › Reglas**, crea una versión con fuente, artículo, vigencia y casos de comprobación.
2. Quien responde por impuestos la valida. Sin validación no calcula.
3. Si cambia la norma, termina la versión anterior y crea otra. Los documentos viejos conservan la suya.

Las fórmulas usan un conjunto cerrado de operaciones descrito en `apps/server/modules/compliance/engine.py`. No ejecutan código.
