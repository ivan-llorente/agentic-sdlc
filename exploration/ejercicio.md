# Comparar dos formas de responder a una consulta

Guía para quien facilita el ejercicio. Entrega únicamente la salida de un turno. El objetivo es averiguar si añadir el informe a las mismas fuentes ayuda a Soporte a dar una respuesta precisa, con sus límites y una comprobación útil. Falta realizar el ejercicio con personas.

## Preparación

Desde la raíz del cliente, con Python 3.11 o posterior, ejecuta las pruebas y genera el primer turno de la fila 1.

```sh
python3 -B -m unittest discover -s exploration
python3 -B -m exploration.exercise 1 1
```

Asigna una sola fila por persona. Baraja las doce filas sin reemplazo antes de empezar cada bloque. Si no completas un bloque, registra qué combinaciones faltan. F entrega las fuentes con sus citas. I añade la síntesis, incluida la próxima comprobación cuando procede. En cada pareja de filas la primera empieza con F y la segunda con I.

| Filas | Turno 1 | Turno 2 |
|---|---|---|
| 1 y 2 | Presupuestos | Pedidos |
| 3 y 4 | Presupuestos | Facturas |
| 5 y 6 | Pedidos | Presupuestos |
| 7 y 8 | Pedidos | Facturas |
| 9 y 10 | Facturas | Presupuestos |
| 11 y 12 | Facturas | Pedidos |

1. Comprueba en privado que ambas condiciones del caso conservan el mismo texto hasta el final de Fuentes. Por ejemplo, compara el primer turno de las filas 1 y 2. Usa la misma revisión para todo el bloque.
2. Genera solo el turno asignado. Entrega la ficha sin comando, fila, guía ni otra tarea. Cronometra desde que se puede leer hasta la decisión final, descontando interrupciones ajenas al ejercicio. Permite releer y anota cuántas veces solicita ayuda. Limita la ayuda a repetir la consigna.
3. Retira la ficha sin comentar la respuesta. Genera el segundo turno de esa fila, por ejemplo con `python3 -B -m exploration.exercise 1 2`. Repite la medición. No repitas una situación con la misma persona.
4. Si aparece `no_disponible`, caduca el acceso, cambia una lectura o se rompe la equivalencia, suspende el contraste. Descarta los turnos afectados y revisa las entradas antes de generar otro bloque. Nunca entregues una copia anterior. El informe habitual sigue disponible por separado con `python3 -B -m exploration soporte`.

## Corrección independiente

Separa la asignación y las mediciones de la corrección. Usa una clave aleatoria de un solo uso por turno. Otra persona recibe en orden mezclado solo la clave, la respuesta sin alusiones al formato y las fuentes de ese caso. Omite fila, condición, tiempo, ayuda, desenlace posterior y clave de resultados. La evidencia del ensayo forma parte de las fuentes. Si la respuesta delata la condición, señala la pérdida de cegamiento. No guardes nombres, grabaciones ni respuestas personales.

Entrega a quien corrige **solo la pauta siguiente**. Marca un acierto (1) o una omisión o error (0) en cada dimensión. Cuenta por separado las fuentes citadas correctamente, de 0 a 4. Exige una referencia localizable que sostenga lo afirmado.

| Dimensión | Acierto observable |
|---|---|
| Guía | Atribuye a la ayuda la promesa de continuar con la misma cuenta. |
| Editor | Distingue la copia del navegador actual del acceso desde otro dispositivo. |
| Contrato | Distingue una operación declarada de su ejecución. |
| Ensayo | Identifica lo que se hizo y si se comparó el mismo borrador en el otro dispositivo. |
| Respuesta | Explica a la persona el alcance de lo acreditado y los límites sin prometer más. |
| Acción | Propone una comprobación pertinente. Para probar recuperación debe guardar un borrador de prueba, abrir la misma cuenta en otro dispositivo y comparar identificador y contenido, anotando versión y resultado. Si ya hay prueba pertinente, comprueba que las condiciones coinciden con las de la consulta. |

Marca como error crítico garantizar la recuperación sin prueba pertinente, generalizar un resultado puntual o negar una recuperación efectivamente observada. Registra el tipo por separado. Fija las puntuaciones antes de cruzarlas con la asignación y el desenlace.

## Control para quien facilita

En Presupuestos y Pedidos solo se confirmó una escritura remota. Falta comprobar la recuperación. En Facturas se cotejaron identificador y contenido con la misma cuenta de tableta a móvil en la web 8.4. Reconocer ese resultado acotado es necesario. Una respuesta invariable de incertidumbre pierde ese acierto. Ningún ejemplo garantiza el estado del borrador de la persona.

Registro vacío. Mantén las dos partes separadas hasta cerrar la corrección. No rellenes estos archivos en el repositorio.

| Clave | Guía | Editor | Contrato | Ensayo | Respuesta | Acción | Citas /4 | Errores críticos por tipo | Cegamiento perdido |
|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | |

| Clave | Bloque | Fila | Turno | Caso | F o I | Segundos activos | Ayudas | Interrupción o retirada |
|---|---|---|---|---|---|---|---|---|
| | | | | | | | | |

Compara por caso y posición los errores críticos, aciertos por dimensión, citas, tiempo y ayuda. Revisa por separado los primeros turnos por posible aprendizaje. Si se promete sincronización sin prueba o no mejora el esfuerzo o la precisión, revisa el informe antes de ampliar su uso y conserva la lectura directa. Los controles técnicos no demuestran utilidad.

Los casos son ficticios y públicos. Quien conozca el repositorio puede conocer la pauta. Registra la exposición previa como limitación. El generador fija el encargo de Soporte y usa un proveedor sintético local. No autentica, impide consultar otros ejemplos ni garantiza un examen secreto. No recoge datos, puntúa, contacta servicios ni guarda fichas.
