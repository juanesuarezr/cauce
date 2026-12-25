# 0002. El dinero es exacto y se redondea en un solo lugar

**Decisión.** Los valores son `Decimal` en Python, enteros de centavos en la base y texto en la API. `core/money.py` redondea a centavos, mitad hacia arriba. Un reparto entrega los centavos sobrantes por el método del mayor residuo. El redondeo al peso o al mil pertenece a cada regla fiscal.

**Por qué.** Un número binario no representa 0,10. Un total distinto entre pantalla y libros destruye la confianza.

**Consecuencias.** La interfaz nunca convierte dinero a número. Las pruebas de propiedades exigen que repartir conserve cada centavo.
