# Reabrir una exploración

Para comparar la lectura directa y el informe con Soporte, consulta la [guía del ejercicio](ejercicio.md).

Desde la raíz del repositorio, con Python 3.11 o posterior y su biblioteca estándar, ejecuta cada ejemplo en un proceso nuevo.

```sh
python3 -B -m exploration plataforma
python3 -B -m exploration soporte
python3 -B -m exploration guia
python3 -B -m exploration fallo
python3 -B -m unittest discover -s exploration
```

| Ejemplo sintético | Qué comprobar en el JSON |
|---|---|
| `plataforma` | «Guardar» en Editor y en Preferencias tiene significados distintos. |
| `soporte` | La guía promete continuidad, el editor escribe localmente y el contrato describe el guardado. La pregunta sigue pendiente. |
| `guia` | Se mantiene la promesa y una comprobación útil. El informe no menciona otras fuentes. |
| `fallo` | Se devuelve solo `{"estado": "no_disponible"}` y el proceso termina con código 1. |

Empieza por `preguntas`. En Presupuestos, Soporte puede crear un borrador de prueba, abrir la misma cuenta en otro dispositivo y comparar el identificador y el contenido. Incluso una escritura remota deja pendiente la recuperación. Cada tramo enlaza mediante `citas` con las `evidencias` de `fuentes`, donde se puede leer el texto. Una fecha anterior identifica el respaldo conservado tras una lectura incompleta. La cobertura se refiere a cada fuente y ámbito consultados.

## Cómo se construye

* [domain.py](domain.py) ordena las lecturas dentro de cada fuente y ámbito por corte entero. La revisión identifica contenido inmutable. La clave del elemento distingue identidades aunque coincida el nombre. Si una revisión discrepa consigo misma, se señala el conflicto sin desempatar por orden ni rescatar una versión anterior para esa clave.
* `completa` establece el límite de búsqueda hacia atrás, incluso si trae cero elementos. `recortada` solo aporta testigos. `fallida` y `formato_desconocido` no aportan testigos. Los resultados anteriores autorizados se fechan y se marcan. No se deduce unicidad. Las copias comparten un identificador de procedencia opaco suministrado por el proveedor. `origenes_distintos` cuenta esos grupos en los tramos visibles.
* [application.py](application.py) define el puerto `Provider`. El host fija organización, audiencia y propósito en `Request`. En cada llamada a `reopen`, el proveedor de confianza entrega una vista nueva, inmutable y autorizada para ese encargo. Debe incluir solo revisiones enumerables y legibles, con el historial necesario para interpretar las retiradas. Si no puede establecerlo debe abstenerse. Justo antes de devolver el resultado se exige confirmación explícita de la vigencia de la vista entera. Un cambio o fallo descarta la respuesta.
* [synthetic.py](synthetic.py) simula permisos por encargo, fuente, ámbito, revisión y corte. Exige ambos permisos expresos. El host aporta por separado los mandatos de interpretación. [example.py](example.py) contiene los datos ficticios y [__main__.py](__main__.py) conecta el ejemplo.

### Verificar la retirada de una revisión

El proveedor conoce el historial íntegro por fuente y ámbito. Una lectura completa sustituye los cortes anteriores incluso si se pierde el permiso de consultarla. El proveedor excluye el historial sustituido por esa lectura antes de entregar la vista. No envía marcas de cortes ocultos. El dominio conserva los reintentos visibles para detectar desacuerdos sobre la misma revisión. Si el proveedor no puede acreditar el límite de sustitución, debe abstenerse.

```sh
python3 -B -m unittest exploration.test_application.Access.test_revoked_complete_reading_cannot_restore_replaced_history
```

La prueba retira acceso a un vaciado situado entre una guía y un fallo. Compara el JSON íntegro con el obtenido al preparar la vista directamente sin la guía sustituida ni el vaciado. Repite con las lecturas invertidas y con un testigo parcial posterior, otro ámbito y otra fuente.

## Añadir una pregunta

El integrador prepara una `Question` con ámbito, clave, pregunta, objetivo, próxima comprobación, responsable posible y enlaces. El `Mandate` autoriza sus textos para un encargo concreto. Si dependen de otras evidencias, hay que declarar **todas** en `requires`. Si falta alguna o ha quedado desactualizada, se omite esa propuesta. Una tupla vacía significa que los textos están autorizados por derecho propio. Siempre se exige al menos un enlace respaldado.

Cada `Link` describe un tramo y enumera todas las referencias que lo sostienen. Una referencia identifica fuente, ámbito, revisión y clave. Los enlaces incompletos quedan fuera del cálculo. Las inferencias requieren citas del corte actual. Dos asignaciones incompatibles del mismo conjunto de referencias producen una ambigüedad explícita.

Solo un `ensayo` vigente marcado por el integrador con `for_goal=True` puede respaldar o refutar el objetivo. Un resultado `positivo` lo respalda en ese ámbito, un `negativo` aporta un contraejemplo y la presencia de ambos en testimonios distintos produce conflicto. Sin resultado válido la cuestión queda pendiente. Un contrato o una coincidencia de nombres nunca bastan.

## Límites

Los perfiles de la demostración son datos de prueba que cualquiera puede ejecutar. No hay autenticación, aislamiento empresarial ni extracción automática. Se presupone un integrador de confianza que acredita identidades, procedencia, cobertura, dependencias y pertinencia de los ensayos. Los textos importados son evidencia, carecen de autoridad para conceder permisos o aprobar normas. El paquete no conserva informes, no modifica conocimiento ni requiere red, Git o un proveedor externo. Para desconectarlo basta con dejar de invocarlo.
